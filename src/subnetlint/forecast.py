"""What the next epoch pays, and how that changes if a validator sets other weights or the owner changes a setting."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .metrics.stats import share
from .model import Metagraph
from .sim.epoch import U16, EpochResult, counted, next_epoch_block, run_epochs

# Settings that change the arithmetic of an epoch, with the parser for each.
_BOOL = {"on": True, "true": True, "1": True, "off": False, "false": False, "0": False}
SETTINGS = {"kappa": "share", "bonds_penalty": "share", "alpha_low": "share", "alpha_high": "share", "yuma3": "bool",
            "liquid_alpha": "bool", "bonds_moving_avg": "int", "alpha_steepness": "int", "activity_cutoff": "int",
            "consensus_mode": "mode"}


def parse_setting(text: str) -> Tuple[str, Any]:
    """``kappa=0.6`` -> ("kappa", 39321). Shares are written 0..1 and stored as u16, like on chain."""
    name, eq, val = text.partition("=")
    kind = SETTINGS.get(name)
    if not eq or not kind:
        raise ValueError("--set takes NAME=VALUE with NAME one of: %s" % ", ".join(sorted(SETTINGS)))
    try:
        if kind == "bool":
            return name, _BOOL[val.lower()]
        if kind == "mode":
            return name, {"yuma": "yuma", "null": "null"}[val.lower()]
        num = float(val) if kind == "share" else int(val)
        if num < 0 or (kind == "share" and num > 1) or (name == "bonds_moving_avg" and num > 1_000_000):
            raise ValueError
    except (KeyError, ValueError):
        raise ValueError("bad value for %s: %r (%s)" % (name, val, {
            "bool": "on or off", "mode": "yuma or null", "share": "a number from 0 to 1", "int": "a whole number in range"}[kind]))
    return name, int(num * U16) if kind == "share" else num


def load_weights(path: str) -> Dict[int, float]:
    """``{"uids": [..], "weights": [..]}``, ``{"12": 0.5, ...}`` or ``[[12, 0.5], ...]``. Any non-negative scale."""
    with open(path) as fh:
        d = json.load(fh)
    try:
        if isinstance(d, dict) and "uids" in d:
            if len(d["uids"]) != len(d["weights"]):
                raise ValueError("uids and weights have different lengths")
            pairs = list(zip(d["uids"], d["weights"]))
        else:
            pairs = list(d.items()) if isinstance(d, dict) else [tuple(x) for x in d]
        out = {int(u): float(w) for u, w in pairs}
        if len(out) != len(pairs):
            raise ValueError("a uid appears twice")
        if not all(np.isfinite(w) and w >= 0 for w in out.values()):
            raise ValueError("weights must be finite and not negative")
    except (TypeError, KeyError, ValueError) as ex:
        raise ValueError("%s: not a weights file (%s)" % (path, ex))
    return out


def find_uid(m: Metagraph, who: str) -> int:
    """Accept a uid or a hotkey address."""
    if who in m.hotkeys:
        return m.hotkeys.index(who)
    if who.isdigit() and int(who) < m.n:
        return int(who)
    raise ValueError("no uid or hotkey %s on subnet %d" % (who, m.netuid))


def pick_mechanism(m: Metagraph, mechanism: Optional[int] = None) -> int:
    """Which mechanism new weights are meant for. Only asks if more than one pays."""
    count = max(1, len(m.mechanisms))
    split = ", ".join("%d (%.4g%% of emission)" % (k, 100 * s) for k, s in enumerate(m.mechanism_split))
    if mechanism is not None:
        if not 0 <= mechanism < count:
            raise ValueError("subnet %d has no mechanism %d%s" % (m.netuid, mechanism, ", only " + split if split else ""))
        return mechanism
    if len(m.paying()) > 1:
        raise ValueError("subnet %d has several mechanisms: %s. Say which one the weights are for: --mechanism K" % (m.netuid, split))
    return m.paying()[0]


def with_weights(m: Metagraph, uid: int, weights: Dict[int, float], mechanism: Optional[int] = None) -> Tuple[Metagraph, List[str]]:
    """The subnet as if ``uid`` had just set ``weights``, and the reasons the chain would reject or ignore them."""
    if m.mechanisms:
        k = pick_mechanism(m, mechanism)
        one, notes = with_weights(m.mechanism(k), uid, weights)
        mechs = list(m.mechanisms)
        mechs[k] = replace(mechs[k], weights=one.weights, last_update=one.last_update)
        if m.mechanism_split[k] == 0:
            notes.append("mechanism %d gets no emission, so its weights change nobody's pay" % k)
        own = dict(weights=one.weights, last_update=one.last_update) if k == 0 else {}
        return replace(m, mechanisms=mechs, **own), notes
    p, notes = m.params, []
    bad = sorted(u for u in weights if not 0 <= u < m.n)
    if bad:
        raise ValueError("weights name uids that do not exist on subnet %d: %s" % (m.netuid, bad[:8]))
    row = np.zeros(m.n)
    for u, w in weights.items():
        row[u] = w
    if row.max(initial=0) <= 0:
        raise ValueError("all weights are zero")
    row = np.round(row / row.max() * U16)        # what the SDK submits: scaled to a maximum of 65535
    if not m.validator_permit[uid] and uid != m.owner_uid:
        notes.append("uid %d has no validator permit, so its weights do not count" % uid)
    if m.null_consensus and uid != int(np.argmax(m.stake)):
        notes.append("the subnet runs Null consensus and uid %d is not the highest-stake validator, so its weights do not count" % uid)
    if p.stake_threshold and m.stake[uid] < p.stake_threshold:
        notes.append("stake %.0f is below the chain's threshold of %.0f, so its weights do not count" % (m.stake[uid], p.stake_threshold))
    named = int((row > 0).sum())
    if named < min(p.min_allowed_weights, m.n) and not (named == 1 and row[uid] > 0):
        notes.append("only %d uids have weight, the subnet requires %d: the chain would reject this" % (named, p.min_allowed_weights))
    if row[uid] > 0 and uid != m.owner_uid:
        notes.append("weight on the validator's own uid is ignored")
    top = row.max() / row.sum()
    if p.max_weights_limit < 65535 and top > p.max_weights_limit / U16 and named > 1:
        notes.append("largest weight is %.1f%%, the subnet allows %.1f%%: the chain would reject this"
                     % (100 * top, 100 * p.max_weights_limit / U16))
    wait = m.last_update[uid] + p.weights_rate_limit - m.block
    if m.weights[uid].any() and wait > 0:
        notes.append("rate limit: uid %d can set weights again in %d blocks" % (uid, wait))
    W, lu = m.weights.copy(), m.last_update.copy()
    W[uid], lu[uid] = row / row.sum(), max(m.block, int(m.registered_at.max()) + 1)
    return replace(m, weights=W, last_update=lu), notes


def move_market(m: Metagraph, uid: int, current: Dict[int, float], mechanism: Optional[int] = None) -> Tuple[Metagraph, List[str]]:
    """The subnet as if every voting validator's weights had moved the way ``uid``'s own scoring has moved.

    What is on chain is up to two epochs old, and scores have moved since, for everybody. ``current`` is what the code
    that ``uid`` runs today would submit now; the difference to its weights on chain is the move. Without this, new weights
    are compared with everyone else's old ones, and a perfectly good update looks like a loss of trust.
    """
    if m.mechanisms:
        k = pick_mechanism(m, mechanism)
        one, notes = move_market(m.mechanism(k), uid, current)
        mechs = list(m.mechanisms)
        mechs[k] = replace(mechs[k], weights=one.weights, last_update=one.last_update)
        return replace(m, mechanisms=mechs, **(dict(weights=one.weights, last_update=one.last_update) if k == 0 else {})), notes
    if not m.weights[uid].any():
        return m, ["uid %d has no weights on chain, so how far scores have moved since the others voted is unknown" % uid]
    now, _ = with_weights(m, uid, current)
    voting = m.weights.any(axis=1) & (m.last_update + m.params.activity_cutoff >= m.block)
    W, lu = m.weights.copy(), m.last_update.copy()
    moved = np.maximum(W[voting] + now.weights[uid] - m.weights[uid], 0.0)
    total = moved.sum(axis=1, keepdims=True)
    W[voting] = np.where(total > 0, moved / np.where(total > 0, total, 1.0), W[voting])
    lu[voting] = now.last_update[uid]
    return replace(m, weights=W, last_update=lu), []


@dataclass
class Forecast:
    metagraph: Metagraph
    block: int
    base: EpochResult
    new: Optional[EpochResult]
    changes: List[str]
    notes: List[str]
    uid: Optional[int] = None
    epochs: int = 1
    weights: Optional[np.ndarray] = None       # the uid's new weights as the epoch counts them, summing to 1
    mechanism: int = 0                         # which mechanism they are for

    def clipped(self) -> List[Tuple[int, float, float]]:
        """Where the new weights lose trust: (uid, weight, consensus) for weights above consensus, largest loss first."""
        if self.weights is None or self.new is None or self.metagraph.null_consensus:
            return []
        c = (self.new.mechanisms[self.mechanism] if self.new.mechanisms else self.new).consensus
        lost = self.weights - c
        return [(int(u), float(self.weights[u]), float(c[u])) for u in np.argsort(-lost, kind="stable") if lost[u] > 0.5 / U16]

    @property
    def result(self) -> EpochResult:
        return self.new or self.base

    def to_dict(self) -> Dict[str, Any]:
        m, r, b = self.metagraph, self.result, self.base
        ss = share(m.stake * m.validator_permit)

        def pair(name: str, u: int) -> Dict[str, float]:
            return {"now": round(float(getattr(b, name)[u]), 6), "changed": round(float(getattr(r, name)[u]), 6)}

        daily = [m.alpha_per_day(x.incentive, x.dividends) for x in (b, r)]

        def pay(k: int, u: int) -> Dict[str, float]:
            return {"now": round(float(daily[0][k][u]), 3), "changed": round(float(daily[1][k][u]), 3)}

        inc = np.flatnonzero((b.incentive > 0) | (r.incentive > 0))
        return {"tool": "subnetlint", "kind": "forecast", "netuid": m.netuid, "name": m.name, "network": m.network, "block": m.block,
                "epoch_block": self.block, "epochs": self.epochs, "changes": self.changes, "notes": self.notes, "uid": self.uid,
                "miner_incentive_moved": round(float(np.abs(r.incentive - b.incentive).sum() / 2), 6),
                "clipped": [{"uid": u, "weight": round(w, 6), "consensus": round(c, 6)} for u, w, c in self.clipped()],
                "validators": [{"uid": int(u), "hotkey": m.hotkeys[u], "stake_share": round(float(ss[u]), 6),
                                "votes": bool(r.active_stake[u] > 0), "validator_trust": pair("validator_trust", u),
                                "dividends": pair("dividends", u), "alpha_per_day": pay(1, u)} for u in sorted(_validators(m), key=lambda u: -m.stake[u])],
                "miners": [{"uid": int(u), "hotkey": m.hotkeys[u], "withheld": u in (m.owner_uids or []),
                            "incentive": pair("incentive", u), "alpha_per_day": pay(0, u)} for u in sorted(inc, key=lambda u: -r.incentive[u])]}


def _validators(m: Metagraph) -> List[int]:
    return [int(u) for u in range(m.n) if m.validator_permit[u] or u == m.owner_uid]


def forecast(m: Metagraph, settings: Sequence[Tuple[str, Any]] = (), uid: Optional[int] = None,
             weights: Optional[Dict[int, float]] = None, epochs: int = 1, mechanism: Optional[int] = None,
             current: Optional[Dict[int, float]] = None) -> Forecast:
    """Compute the next epoch as things stand, and again with the given settings and/or ``uid``'s new weights.

    Bonds build up slowly, so a change needs several ``epochs`` to show its full effect on dividends. ``mechanism`` says
    which one the weights are for if the subnet has several. ``current`` is what the code ``uid`` runs today would submit
    now; the new weights are then compared with that, see ``move_market``.
    """
    changes: List[str] = []
    notes: List[str] = []
    row, k, start = None, 0, m
    if current is not None:
        if uid is None or weights is None:
            raise ValueError("current weights are what the new ones are compared with: give weights and uid too")
        k = pick_mechanism(m, mechanism)
        start, more = move_market(m, uid, current, k)
        start, _ = with_weights(start, uid, current, k)
        notes += more
    base, cur = run_epochs(start, epochs), start
    if weights is not None:
        if uid is None:
            raise ValueError("say whose weights these are: --uid UID or hotkey")
        k = pick_mechanism(m, mechanism)
        cur, _ = with_weights(start, uid, weights, k)
        notes += with_weights(m, uid, weights, k)[1]
        changes.append("uid %d sets %d weights%s%s" % (uid, sum(w > 0 for w in weights.values()),
                                                       " in mechanism %d" % k if m.mechanisms else "",
                                                       " instead of what its current code would set now" if current is not None else ""))
        if current is None and not m.null_consensus:
            notes.append("the other validators' weights are the ones on chain. If scores have moved since, this looks worse than it will "
                         "be; --current FILE (what your current code would set now) corrects for that")
        row = counted(cur.mechanism(k), uid)
    if settings:
        cur = replace(cur, params=replace(cur.params, **dict(settings)))
        changes += ["%s: %s -> %s" % (k, getattr(m.params, k), v) for k, v in settings]
    if m.params.commit_reveal and not m.null_consensus:
        notes.append("commit-reveal is on: weights still hidden may be revealed at the epoch and are not included")
    if m.mechanisms:
        notes.append("the subnet has %d mechanisms; all numbers are blended by their share of emission: %s"
                     % (len(m.mechanisms), ", ".join("%.4g%%" % (100 * s) for s in m.mechanism_split)))
    elif (m.params.mechanisms or 1) > 1:
        notes.append("the subnet has %d mechanisms and this snapshot has the data of the first only; record a new one" % m.params.mechanisms)
    return Forecast(m, next_epoch_block(m) + (epochs - 1) * m.params.tempo, base, run_epochs(cur, epochs) if changes else None,
                    changes, notes, uid, epochs, row, k)


def render_forecast(fc: Forecast, limit: int = 12) -> str:
    from .report.text import _t

    d, m = fc.to_dict(), fc.metagraph
    changed = fc.new is not None

    def cell(k: str, scale: float, fmt: str):
        def f(r):
            a, b = fmt % (scale * r[k]["now"]), fmt % (scale * r[k]["changed"])
            return a if not changed else "%s -> %s" % (a, b) if a != b else a
        return f

    L = ["subnet %d%s (%s)  block %d  %s around block %d (in %d blocks)"
         % (m.netuid, m.name and " " + m.name, m.network, m.block, "next epoch" if fc.epochs == 1 else "%d epochs ahead," % fc.epochs, fc.block,
            fc.block - m.block)]
    L += ["change: " + c for c in fc.changes] + ["note: " + n for n in fc.notes]
    if changed:
        mine = next((v for v in d["validators"] if v["uid"] == fc.uid), None)
        if mine:
            t, v, a = mine["validator_trust"], mine["dividends"], mine["alpha_per_day"]
            L.append("effect on uid %d: trust %.3f -> %.3f, dividends %.2f%% -> %.2f%%%s" % (
                fc.uid, t["now"], t["changed"], 100 * v["now"], 100 * v["changed"],
                " (%+.0f%%)" % (100 * (v["changed"] / v["now"] - 1)) if v["now"] > 0 else ""))
            if a["now"] >= 1 or a["changed"] >= 1:
                L.append("that is about {:,.0f} -> {:,.0f} alpha a day for the hotkey and those who delegate to it".format(a["now"], a["changed"]))
        L.append("%.1f%% of incentive moves to other uids" % (100 * d["miner_incentive_moved"]))
        cut = fc.clipped()
        if mine and cut and mine["validator_trust"]["changed"] < 0.95:
            L += ["", "WEIGHTS ABOVE CONSENSUS (what is above does not count, and is what lowers trust)"] + ["  " + x for x in _t(cut[:5], [
                ("uid", lambda r: str(r[0])), ("hotkey", lambda r: m.hotkeys[r[0]][:10] + ".."), ("yours%", lambda r: "%.2f" % (100 * r[1])),
                ("consensus%", lambda r: "%.2f" % (100 * r[2])), ("trust lost", lambda r: "%.3f" % (r[1] - r[2]))])]
            if len(cut) > 5:
                L.append("  and %d more uids, together %.3f" % (len(cut) - 5, sum(w - c for _, w, c in cut[5:])))
    vals = d["validators"]
    show = vals[:limit] + [v for v in vals[limit:] if v["uid"] == fc.uid]
    mark = lambda r: "%d%s" % (r["uid"], " *" if r["uid"] == fc.uid else "")  # noqa: E731
    L += ["", "VALIDATORS (top by stake)"] + ["  " + x for x in _t(show, [
        ("uid", mark), ("hotkey", lambda r: r["hotkey"][:10] + ".."), ("stake%", lambda r: "%.1f" % (100 * r["stake_share"])),
        ("votes", lambda r: "yes" if r["votes"] else "no"),
        ("vtrust", cell("validator_trust", 1, "%.3f")), ("dividend%", cell("dividends", 100, "%.2f"))])]
    miners = d["miners"]
    if changed:
        miners = sorted(miners, key=lambda r: -abs(r["incentive"]["changed"] - r["incentive"]["now"]))
    L += ["", "INCENTIVE (%s)" % ("largest changes" if changed else "top uids")] + ["  " + x for x in _t(miners[:limit], [
        ("uid", mark), ("hotkey", lambda r: r["hotkey"][:10] + ".."), ("incentive%", cell("incentive", 100, "%.2f")),
        ("", lambda r: "burned/recycled" if r["withheld"] else "")])]
    return "\n".join(x.rstrip() for x in L) + "\n"
