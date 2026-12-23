"""One consensus epoch, computed offline the way the chain computes it.

Follows ``epoch_mechanism`` in the public subtensor runtime: activity and permit masks, self-weight and re-registration
masks, stake-weighted median clipping at kappa, bonds with an exponential moving average, both bond algorithms (classic
and Yuma3), liquid alpha, the bonds penalty, and Null consensus. The chain uses fixed-point numbers and this uses
floats, so results can differ in the last stored digit; ``subnetlint replay --netuid N`` measures the difference on a
real epoch. Not modelled: mechanisms above 0 (the chain blends dividends, trust and consensus over all of them), and the
mask for miners registered after a still-hidden weight commit.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

import numpy as np

from ..metrics.stats import share
from ..model import Metagraph, Params

U16 = 65535.0


@dataclass
class EpochResult:
    consensus: np.ndarray
    incentive: np.ndarray
    dividends: np.ndarray
    validator_trust: np.ndarray
    bonds: np.ndarray            # raw 0..65535, as the chain would store them
    active_stake: np.ndarray     # share of stake that voted


def col_normalize(m: np.ndarray) -> np.ndarray:
    s = m.sum(0)
    return m / np.where(s > 0, s, 1.0)


def weighted_median(stake: np.ndarray, weights: np.ndarray, kappa: float) -> np.ndarray:
    """Per column: the smallest weight w such that validators above w hold less than ``kappa`` of the stake."""
    order = np.argsort(weights, axis=0, kind="stable")
    cum = np.cumsum(stake[order], axis=0)
    pos = (cum > (1.0 - kappa) + 1e-9).argmax(axis=0)
    return np.take_along_axis(weights, order, axis=0)[pos, np.arange(weights.shape[1])]


def liquid_alpha(p: Params, consensus: np.ndarray, w: np.ndarray, bonds: np.ndarray) -> np.ndarray:
    lo, hi = p.alpha_low / U16, p.alpha_high / U16
    diff = np.where(w >= bonds, np.clip(w - consensus, 0, 1), np.clip(bonds - w, 0, 1))
    sig = 1.0 / (1.0 + np.exp(np.clip(-p.alpha_steepness / 100.0 * (diff - 0.5), -20, 20)))
    return np.clip(lo + sig * (hi - lo), lo, hi)


def consensus_step(weights: np.ndarray, stake: np.ndarray, bonds: np.ndarray, p: Params,
                   previous_consensus: Optional[np.ndarray] = None) -> EpochResult:
    """The arithmetic core. ``stake`` is active stake summing to 1, ``bonds`` are raw u16, weights rows sum to 1 or 0."""
    voting = stake > 0
    consensus = (weighted_median(share(stake[voting]), weights[voting], p.kappa / U16) if voting.any()
                 else np.zeros(weights.shape[1]))
    clipped = np.minimum(weights, consensus)
    incentive = share(stake @ clipped)
    wb = weights + p.bonds_penalty / U16 * (clipped - weights)
    alpha = 1.0 - p.bonds_moving_avg / 1e6
    if p.yuma3:
        old = bonds / U16
        ref = consensus
        if p.liquid_alpha:
            use_prev = p.liquid_alpha_mode == "previous" or (p.liquid_alpha_mode == "auto" and p.bonds_penalty == 65535)
            if use_prev and previous_consensus is not None:
                ref = previous_consensus
        if p.liquid_alpha and ref.any():
            a = liquid_alpha(p, ref, wb, old)
            new = np.where(wb > 0, np.minimum((1 - a) * old + a * wb, 1.0), 0.0)
        else:
            new = alpha * wb + (1 - alpha) * old
        dividends = share((col_normalize(new) * incentive).sum(1) * stake)
    else:
        delta = col_normalize(wb * stake[:, None])
        new = col_normalize(alpha * delta + (1 - alpha) * col_normalize(bonds))
        dividends = share(new @ incentive)
        top = new.max(0)
        new = new / np.where(top > 0, top, 1.0)
    return EpochResult(consensus, incentive, dividends, clipped.sum(1), np.floor(new * U16 + 1e-6), stake)


class CannotSimulate(ValueError):
    """The snapshot lacks what an epoch needs."""


def next_epoch_block(m: Metagraph) -> int:
    return max(m.block + 1, (m.last_epoch or m.block) + m.params.tempo)


def run_epoch(m: Metagraph, block: Optional[int] = None) -> EpochResult:
    """What the epoch at ``block`` (default: the next one) pays, if nothing else changes on chain first."""
    p = m.params
    if m.bonds is None or p.consensus_mode is None:
        raise CannotSimulate("this snapshot was recorded before 0.3.0 and has no bonds or consensus settings; "
                             "record a new one with `subnetlint snapshot`")
    if p.consensus_mode not in ("yuma", "null"):
        raise CannotSimulate("unknown consensus mode on chain; this version of subnetlint is too old")
    block = next_epoch_block(m) if block is None else block
    n, permit = m.n, m.validator_permit.copy()
    owner = m.owner_uid
    W = m.weights.copy()
    keep_self = W[owner, owner] if owner is not None else 0.0
    np.fill_diagonal(W, 0.0)
    if owner is not None:
        W[owner, owner] = keep_self
    W[m.last_update[:, None] <= m.registered_at[None, :]] = 0.0   # weights set before the target registered

    if p.consensus_mode == "null":
        row = W[int(np.argmax(m.stake))]
        return EpochResult(np.zeros(n), share(row) if row.any() else np.full(n, 1.0 / n), share(m.stake),
                           np.zeros(n), m.bonds, share(m.stake))

    if owner is not None:
        permit[owner] = True
    stake = np.where(m.stake >= (p.stake_threshold or 0.0), m.stake, 0.0)
    if owner is not None:
        stake[owner] = m.stake[owner]
    stake[~permit | (m.last_update + p.activity_cutoff < block)] = 0.0
    W[~permit] = 0.0
    W = W / np.where(W.sum(1) > 0, W.sum(1), 1.0)[:, None]
    bonds = m.bonds.copy()
    if m.last_epoch:
        bonds[:, m.registered_at >= m.last_epoch + 1] = 0.0
    return consensus_step(W, share(stake), bonds, p, m.consensus)


def run_epochs(m: Metagraph, epochs: int = 1) -> EpochResult:
    """The last of ``epochs`` consecutive epochs, with everyone repeating their current weights on their current schedule."""
    if epochs < 1:
        raise ValueError("epochs must be at least 1")
    for i in range(epochs):
        block = next_epoch_block(m)
        r = run_epoch(m, block)
        m = replace(m, bonds=r.bonds, consensus=r.consensus, last_epoch=block, block=block,
                    last_update=m.last_update + (block - m.block))
    return r
