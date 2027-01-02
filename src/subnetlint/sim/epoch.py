"""One consensus epoch, computed offline the way the chain computes it.

Follows ``epoch_mechanism`` in the public subtensor runtime: activity and permit masks, self-weight and re-registration
masks, stake-weighted median clipping at kappa, bonds with an exponential moving average, both bond algorithms (classic
and Yuma3), liquid alpha, the bonds penalty, and Null consensus. The chain uses fixed-point numbers and this uses
floats, so results can differ in the last stored digit; ``subnetlint replay --netuid N`` measures the difference on a
real epoch. A subnet with several mechanisms runs one epoch per mechanism and blends them by its emission split.
Not modelled: the mask for miners registered after a still-hidden weight commit.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import List, Optional, Sequence, Tuple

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
    mechanisms: List["EpochResult"] = field(default_factory=list)      # each one's own result, if there are several


def col_normalize(m: np.ndarray) -> np.ndarray:
    s = m.sum(0)
    return m / np.where(s > 0, s, 1.0)


def weighted_median(stake: np.ndarray, weights: np.ndarray, kappa: float) -> np.ndarray:
    """Per column: the smallest weight w such that validators above w hold less than ``kappa`` of the stake."""
    order = np.argsort(weights, axis=0, kind="stable")
    enough = np.cumsum(stake[order], axis=0) > (1.0 - kappa) + 1e-9
    enough[-1] = True                      # kappa 0: the highest weight
    pos = enough.argmax(axis=0)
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


TOO_OLD = ("this snapshot was recorded before 0.3.0 and has no bonds or consensus settings; "
           "record a new one with `subnetlint snapshot`")


class CannotSimulate(ValueError):
    """The snapshot lacks what an epoch needs."""


def next_epoch_block(m: Metagraph) -> int:
    if m.params.tempo < 1:
        raise CannotSimulate("the tempo is 0: this subnet has no epochs")
    due = (m.last_epoch or m.block) + m.params.tempo
    return max(m.block + 1, min(due, m.pending_epoch) if m.pending_epoch else due)


def blend(parts: Sequence[EpochResult], split: Sequence[float]) -> EpochResult:
    """Combine mechanisms like the runtime: stored u16 values, weighted, rounded down after every addition.

    The runtime derives each weight from the emission a mechanism got, which was rounded down, with the remainder given to
    mechanism 0. So a product that should be a whole number falls just short of it, except for mechanism 0.
    """
    def mix(name: str) -> np.ndarray:
        acc = np.zeros(len(parts[0].incentive))
        for k, (r, s) in enumerate(zip(parts, split)):
            acc = np.floor(np.maximum(0.0, acc + np.floor(getattr(r, name) * U16 + 1e-6) * s + (-1e-6 if k and s < 1 else 1e-6)))
        return acc / U16

    return EpochResult(
        consensus=mix("consensus"), incentive=np.sum([s * r.incentive for r, s in zip(parts, split)], axis=0),
        dividends=mix("dividends"), validator_trust=mix("validator_trust"), bonds=parts[0].bonds,
        active_stake=np.sum([s * r.active_stake for r, s in zip(parts, split)], axis=0), mechanisms=list(parts))


def usable_weights(m: Metagraph) -> np.ndarray:
    """The weights an epoch looks at: not on oneself (the owner may), not on uids that registered after the vote."""
    W = m.weights.copy()
    own = W[m.owner_uid, m.owner_uid] if m.owner_uid is not None else 0.0
    np.fill_diagonal(W, 0.0)
    if m.owner_uid is not None:
        W[m.owner_uid, m.owner_uid] = own
    W[m.last_update[:, None] <= m.registered_at[None, :]] = 0.0
    return W


def counted(m: Metagraph, uid: int) -> np.ndarray:
    """One validator's weights as an epoch counts them, summing to 1."""
    row = usable_weights(m)[uid]
    return row / row.sum() if row.sum() > 0 else row


VOTE_AGAIN = 3                  # epochs: who voted within this many is expected to vote again before the activity cutoff


def regular_voters(m: Metagraph, epochs: int = 1) -> np.ndarray:
    """Uids that voted within ``epochs`` epochs (or rate limits, if those are longer) before the last epoch, or since."""
    if not m.last_epoch:
        return np.zeros(m.n, dtype=bool)
    rhythm = min(epochs * max(m.params.tempo, m.params.weights_rate_limit), m.params.activity_cutoff)
    return m.last_update + rhythm >= m.last_epoch


def run_epoch(m: Metagraph, block: Optional[int] = None, keep_voting: bool = False) -> EpochResult:
    """What the epoch at ``block`` (default: the next one) pays, if nothing else changes on chain first.

    With ``keep_voting``, validators that voted within the last ``VOTE_AGAIN`` epochs are assumed to do so again in time, with the same weights.
    """
    if m.mechanisms:
        return blend([run_epoch(m.mechanism(k), next_epoch_block(m) if block is None else block, keep_voting)
                      for k in range(len(m.mechanisms))], m.mechanism_split)
    p = m.params
    if m.bonds is None or p.consensus_mode is None:
        raise CannotSimulate(TOO_OLD)
    if p.consensus_mode not in ("yuma", "null"):
        raise CannotSimulate("unknown consensus mode on chain; this version of subnetlint is too old")
    block = next_epoch_block(m) if block is None else block
    n, permit = m.n, m.validator_permit.copy()
    owner = m.owner_uid
    W = usable_weights(m)

    if p.consensus_mode == "null":
        row = W[int(np.argmax(m.stake))]
        return EpochResult(np.zeros(n), share(row) if row.any() else np.full(n, 1.0 / n), share(m.stake),
                           np.zeros(n), m.bonds, share(m.stake))

    if owner is not None:
        permit[owner] = True
    stake = np.where(m.stake >= (p.stake_threshold or 0.0), m.stake, 0.0)
    if owner is not None:
        stake[owner] = m.stake[owner]
    silent = m.last_update + p.activity_cutoff < block
    if keep_voting:
        silent &= ~regular_voters(m, VOTE_AGAIN)
    stake[~permit | silent] = 0.0
    W[~permit] = 0.0
    W = W / np.where(W.sum(1) > 0, W.sum(1), 1.0)[:, None]
    bonds = m.bonds.copy()
    if m.last_epoch:
        bonds[:, m.registered_at >= m.last_epoch + 1] = 0.0
    return consensus_step(W, share(stake), bonds, p, m.consensus)


def step(m: Metagraph) -> Tuple[Metagraph, EpochResult]:
    """Run the next epoch: the subnet right after it, and what it paid. Regular voters keep their weights and their rhythm."""
    block = next_epoch_block(m)
    r, passed = run_epoch(m, block, keep_voting=True), block - (m.last_epoch or m.block)

    def voted(k: int) -> np.ndarray:            # the others' last vote stays where it is, so they reach the cutoff at some point
        one = m.mechanism(k)
        return np.where(regular_voters(one, VOTE_AGAIN), np.minimum(one.last_update + passed, block), one.last_update)

    mechs = [replace(x, bonds=q.bonds, consensus=q.consensus, last_update=voted(k))
             for k, (x, q) in enumerate(zip(m.mechanisms, r.mechanisms))]
    return replace(m, bonds=r.bonds, consensus=r.consensus, last_epoch=block, pending_epoch=None, block=block,
                   last_update=mechs[0].last_update if mechs else voted(0), mechanisms=mechs), r


def run_epochs(m: Metagraph, epochs: int = 1) -> EpochResult:
    """The last of ``epochs`` consecutive epochs, with everyone repeating their current weights on their current schedule."""
    if epochs < 1:
        raise ValueError("epochs must be at least 1")
    for _ in range(epochs):
        m, r = step(m)
    return r
