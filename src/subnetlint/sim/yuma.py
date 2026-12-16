"""A compact, offline re-implementation of Yuma-style consensus.

It follows the public description: a stake-weighted quantile (kappa) per miner
clips validator weights, incentive is the stake-weighted sum of clipped
weights, bonds accumulate with an EMA and drive dividends. It is an
*approximation* meant for unit-testing incentive mechanisms; ``replay`` measures
how close it is to a live subnet.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np

from ..metrics.stats import share


@dataclass
class YumaResult:
    consensus: np.ndarray
    incentive: np.ndarray
    dividends: np.ndarray
    validator_trust: np.ndarray
    emission: np.ndarray
    bonds: np.ndarray


def yuma(weights: np.ndarray, stake: np.ndarray, permit: np.ndarray, kappa: float = 0.5,
         bonds: Optional[np.ndarray] = None, bond_alpha: float = 0.1,
         incentive_share: float = 0.5) -> YumaResult:
    n = weights.shape[0]
    v = np.flatnonzero(permit)
    out = lambda: np.zeros(n)  # noqa: E731
    if len(v) == 0 or stake[v].sum() <= 0:
        return YumaResult(out(), out(), out(), out(), out(), np.zeros((n, n)))
    S = share(stake[v])
    W = weights[v]
    order = np.argsort(-W, axis=0)
    sw = np.take_along_axis(W, order, axis=0)
    cum = np.cumsum(S[order], axis=0)
    pos = (cum >= kappa - 1e-12).argmax(axis=0)
    C = sw[pos, np.arange(n)]
    Wc = np.minimum(W, C[None, :])
    R = S @ Wc
    inc = share(R)
    vtrust = np.zeros(n)
    vtrust[v] = Wc.sum(1)
    B = S[:, None] * Wc
    cs = B.sum(0)
    cs[cs == 0] = 1.0
    B = B / cs
    if bonds is not None:
        B = bond_alpha * B + (1 - bond_alpha) * bonds[v]
    D = share((B * inc[None, :]).sum(1))
    div = np.zeros(n)
    div[v] = D
    full_bonds = np.zeros((n, n))
    full_bonds[v] = B
    emis = incentive_share * inc + (1 - incentive_share) * div
    return YumaResult(C, inc, div, vtrust, emis, full_bonds)


def replay(m, kappa: float = 0.5) -> Dict[str, float]:
    """Run the simulator on a real snapshot and compare it with the chain's own numbers."""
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
