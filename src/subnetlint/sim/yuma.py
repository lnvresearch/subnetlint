"""Consensus on plain arrays, for unit-testing an incentive mechanism, and replay of a recorded subnet.

``yuma`` is the arithmetic of ``sim.epoch`` without a chain around it: no activity, permit-age or registration masks.
Use ``sim.epoch.run_epoch`` when you have a snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

import numpy as np

from ..metrics.stats import share
from ..model import Params
from .epoch import U16, CannotSimulate, consensus_step, run_epoch


@dataclass
class YumaResult:
    consensus: np.ndarray
    incentive: np.ndarray
    dividends: np.ndarray
    validator_trust: np.ndarray
    emission: np.ndarray
    bonds: np.ndarray            # pass back in as ``bonds`` for the next epoch


def yuma(weights: np.ndarray, stake: np.ndarray, permit: np.ndarray, kappa: float = 0.5,
         bonds: Optional[np.ndarray] = None, bond_alpha: float = 0.1,
         incentive_share: float = 0.5, yuma3: bool = False) -> YumaResult:
    n = weights.shape[0]
    p = Params(kappa=kappa * U16, bonds_penalty=65535, bonds_moving_avg=(1 - bond_alpha) * 1e6, yuma3=yuma3,  # type: ignore[arg-type]
               liquid_alpha=False)
    s = share(np.where(permit, stake, 0.0))
    r = consensus_step(np.where(permit[:, None], weights, 0.0), s,
                       np.zeros((n, n)) if bonds is None else bonds * U16, p)
    emis = incentive_share * r.incentive + (1 - incentive_share) * r.dividends
    return YumaResult(r.consensus, r.incentive, r.dividends, r.validator_trust, emis, r.bonds / U16)


def replay(m, kappa: float = 0.5) -> Dict[str, float]:
    """Run the simulator on a recorded subnet and compare it with the chain's own numbers.

    A single snapshot holds the state after an epoch, so dividends are only indicative. ``replay_live`` is exact.
    """
    try:
        res: Any = run_epoch(m, block=m.last_epoch)
    except CannotSimulate:
        res = yuma(m.weights, m.stake, m.validator_permit, kappa)

    def corr(a, b) -> float:
        if a.std() == 0 or b.std() == 0:
            return float("nan")
        return float(np.corrcoef(a, b)[0, 1])

    mi = m.miners()
    top_c = set(np.argsort(-m.incentive[mi])[:5].tolist())
    top_s = set(np.argsort(-res.incentive[mi])[:5].tolist())
    return {
        "incentive_pearson": corr(res.incentive, m.incentive),
        "incentive_mae": float(np.abs(res.incentive - m.incentive).sum() / 2),
        "dividends_pearson": corr(res.dividends, m.dividends),
        "top5_overlap": len(top_c & top_s) / 5.0,
    }


def replay_live(netuid: int, network: str = "finney", client=None) -> Dict[str, Any]:
    """Recompute the subnet's last epoch from the state one block earlier and compare every uid with what the chain stored.

    Differences are in units of 1/65535, the precision the chain stores. Commit-reveal weights are revealed in the epoch
    block itself, so weights are taken from there. On a subnet with several mechanisms the chain stores incentive per
    mechanism, and the other three blended over all of them; both are compared.
    """
    from ..chain import Client, RpcError, dec_int, fetch_metagraph, netuid_key

    c = client or Client(network)
    at, _ = c.head()
    last = dec_int(c.one(netuid_key("LastEpochBlock", netuid), at), 8)
    if not last:
        raise RpcError("subnet %d does not exist or has not run an epoch yet" % netuid)
    hashes = [c.call("chain_getBlockHash", [b]) for b in (last - 1, last)]
    try:
        before, after = (fetch_metagraph(netuid, client=c, at=h) for h in hashes)
    except RpcError:
        if c.network != "finney":
            raise
        archive = Client("archive")            # ordinary nodes discard state after a while
        before, after = (fetch_metagraph(netuid, client=archive, at=h) for h in hashes)
    before.weights, before.last_update = after.weights, after.last_update
    for x, y in zip(before.mechanisms, after.mechanisms):
        x.weights, x.last_update = y.weights, y.last_update
    res = run_epoch(before, last)
    out: Dict[str, Any] = {"netuid": netuid, "epoch_block": last, "consensus_mode": before.params.consensus_mode,
                           "yuma3": before.params.yuma3, "liquid_alpha": before.params.liquid_alpha, "uids": before.n,
                           "mechanisms": before.params.mechanisms}
    blind = (before.params.mechanisms or 1) > 1 and not before.mechanisms        # says it has several, does not have their data
    for name in ("incentive",) if blind else ("incentive", "consensus", "validator_trust", "dividends"):
        pairs = [(getattr(res, name), getattr(after, name))]
        if name == "incentive" and res.mechanisms:
            pairs = [(r.incentive, x.incentive) for r, x in zip(res.mechanisms, after.mechanisms)]
        diff = np.max([np.abs(np.floor(a * U16 + 1e-6) - np.round(b * U16)) for a, b in pairs], axis=0)
        out[name] = {"max_diff": int(diff.max()), "uids_off_by_more_than_1": int((diff > 1).sum())}
    return out
