"""Synthetic metagraph generator: realistic subnets (and broken ones) without any chain."""
from __future__ import annotations

import hashlib
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np

from ..chain import ss58
from ..model import Metagraph, Params
from .yuma import yuma

SCENARIOS: Dict[str, str] = {
    "healthy": "independent validators with noisy views of the same miner quality",
    "whale": "one validator holds ~85% of validator stake",
    "copier": "one validator republishes another's weights one epoch late",
    "clones": "three validators publish identical weights in the same epoch",
    "stale": "two validators stopped setting weights",
    "dead_miners": "most miners are broken and earn nothing",
    "sybil": "one entity runs many miner slots behind one IP",
    "uniform": "one validator sets uniform weights",
    "no_commit_reveal": "commit-reveal disabled",
}


def _hk(seed: int, i: int) -> str:
    return ss58(hashlib.sha256(("hk:%d:%d" % (seed, i)).encode()).digest())


def _build(n, nv, seed, scen, block, quality, rng, prev_rows=None, victim=None, copier=None):
    p = Params(tempo=360, immunity_period=5000, activity_cutoff=5000, weights_rate_limit=100,
               commit_reveal="no_commit_reveal" not in scen, max_allowed_uids=n, min_allowed_weights=1,
               consensus_mode="yuma", kappa=32767, yuma3=False, bonds_penalty=65535, bonds_moving_avg=900000,
               liquid_alpha=False, liquid_alpha_mode="auto", alpha_low=45875, alpha_high=58982, alpha_steepness=1000,
               stake_threshold=0.0, mechanisms=1)
    permit = np.zeros(n, dtype=bool)
    permit[:nv] = True
    stake = np.zeros(n)
    stake[:nv] = np.exp(rng.normal(8, 0.4, nv))
    if "whale" in scen:
        stake[0] = stake[1:nv].sum() * 6
    W = np.zeros((n, n))
    for i in range(nv):
        noise = np.exp(rng.normal(0, 0.6, n))
        row = quality * noise
        row[:nv] = 0
        W[i] = row / row.sum()
    if "uniform" in scen and nv > 2:
        W[nv - 1] = 0
        W[nv - 1, nv:] = 1.0 / (n - nv)
    if "clones" in scen and nv > 4:
        for i in (1, 2):
            W[i] = W[0]
    if copier is not None and prev_rows is not None:
        W[copier] = prev_rows[victim]
    last = block - rng.integers(10, 300, n)
    if "stale" in scen and nv > 3:
        last[nv - 1] = block - 40000
        last[nv - 2] = block - 90000
    reg = block - rng.integers(6000, 400000, n)
    axons: List[Optional[str]] = [None] * n
    for u in range(nv, n):
        axons[u] = "10.%d.%d.%d:8091" % (u % 250, (u * 7) % 250, 1 + (u * 13) % 250)
    if "sybil" in scen:
        for u in range(nv, min(n, nv + 8)):
            axons[u] = "10.99.0.1:%d" % (9000 + u)
    return p, permit, stake, W, last, reg, axons


def synthetic(n: int = 64, validators: int = 8, seed: int = 0, scenarios: Iterable[str] = ("healthy",),
              block: int = 1_000_000, netuid: int = 999) -> Metagraph:
    """One-epoch synthetic subnet. See :data:`SCENARIOS`."""
    return synthetic_series(n, validators, seed, scenarios, epochs=1, block=block, netuid=netuid)[-1]


def synthetic_series(n: int = 64, validators: int = 8, seed: int = 0,
                     scenarios: Iterable[str] = ("healthy",), epochs: int = 2,
                     block: int = 1_000_000, netuid: int = 999, tempo: int = 360) -> List[Metagraph]:
    """Consecutive snapshots with drifting miner quality; ``bonds`` carry over so dividends evolve."""
    scen = set(scenarios)
    unknown = scen - set(SCENARIOS)
    if unknown:
        raise ValueError("unknown scenario(s): %s (known: %s)" % (sorted(unknown), sorted(SCENARIOS)))
    rng = np.random.default_rng(seed)
    nm = n - validators
    quality = np.zeros(n)
    quality[validators:] = np.exp(rng.normal(0, 0.8, nm))
    if "dead_miners" in scen:
        dead = rng.choice(np.arange(validators, n), size=int(0.7 * nm), replace=False)
        quality[dead] = 0.0
    out: List[Metagraph] = []
    bonds = None
    prev_rows = None
    for e in range(epochs):
        quality = quality * np.exp(rng.normal(0, 0.35, n))
        blk = block + e * tempo
        copier, victim = (validators - 1, 0) if "copier" in scen and e > 0 else (None, None)
        p, permit, stake, W, last, reg, axons = _build(n, validators, seed, scen, blk, quality,
                                                       np.random.default_rng(seed * 1000 + e),
                                                       prev_rows, victim, copier)
        r = yuma(W, stake, permit, bonds=bonds)
        bonds = r.bonds
        prev_rows = W.copy()
        out.append(Metagraph(
            netuid=netuid, block=blk, hotkeys=[_hk(seed, i) for i in range(n)], stake=stake,
            incentive=r.incentive, dividends=r.dividends, emission=r.emission * 1.0,
            validator_trust=r.validator_trust, consensus=r.consensus, validator_permit=permit,
            active=np.ones(n, dtype=bool), last_update=last.astype(np.int64),
            registered_at=reg.astype(np.int64), weights=W, axons=axons, params=p,
            bonds=np.floor(r.bonds * 65535 + 1e-6), owner_uids=[], last_epoch=blk,
            network="synthetic", source="synthetic"))
    return out
