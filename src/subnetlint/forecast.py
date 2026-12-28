"""What the next epoch pays, and how that changes if a validator sets other weights or the owner changes a setting."""
from __future__ import annotations

import json
import math
import textwrap
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import btcli
from .metrics.stats import share
from .model import Metagraph
from .sim.epoch import TOO_OLD, U16, CannotSimulate, EpochResult, counted, next_epoch_block, regular_voters, run_epochs

# Settings that change the arithmetic of an epoch, with the parser for each.
_BOOL = {"on": True, "true": True, "1": True, "off": False, "false": False, "0": False}
SETTINGS = {"kappa": "share", "bonds_penalty": "share", "alpha_low": "share", "alpha_high": "share", "yuma3": "bool",
            "liquid_alpha": "bool", "bonds_moving_avg": "int", "alpha_steepness": "int", "activity_cutoff": "int",
            "consensus_mode": "mode", "miners_share": "part", "emission_split": "split"}
MIN_ALPHA_LOW = 1639            # the runtime's lower bound, 0.025
STEEPNESS_MAX = 32767           # stored as i16
OWNER_MAX, VALIDATORS_MAX = 0.33, 0.50          # of the emission; the runtime refuses more
QUIET_EPOCHS = 3                # validators silent for longer are not expected to follow the market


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
        if kind == "split":
            parts = [float(x) for x in val.split(",")]
            if len(parts) != 5 or not all(0 <= x <= 1 for x in parts) or sum(parts) > 1 + 1e-6:
                raise ValueError
            return name, parts
        num = float(val) if kind in ("share", "part") else int(val)
        if not num >= 0 or (kind in ("share", "part") and num > 1) or (name == "bonds_moving_avg" and num > 1_000_000) or (
                name == "alpha_steepness" and num > STEEPNESS_MAX):
            raise ValueError
    except (KeyError, ValueError):
        raise ValueError("bad value for %s: %r (%s)" % (name, val, {
            "bool": "on or off", "mode": "yuma or null", "share": "a number from 0 to 1", "part": "a number from 0 to 1",
            "split": "burned,recycled,owner,validators,miners: five numbers that add up to 1", "int": "a whole number in range"}[kind]))
    if kind != "share":
        return name, num
    return name, math.ceil(num * U16) if name == "alpha_low" else int(num * U16)        # 0.025 itself is allowed


def load_weights(path: str) -> Dict[int, float]:
    """``{"uids": [..], "weights": [..]}``, ``{"12": 0.5, ...}`` or ``[[12, 0.5], ...]``. Any non-negative scale."""
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict) and "uids" in d:
            if len(d["uids"]) != len(d["weights"]):
                raise ValueError("uids and weights have different lengths")
            pairs = list(zip(d["uids"], d["weights"]))
        else:
            pairs = list(d.items()) if isinstance(d, dict) else [tuple(x) for x in d]
        out = {int(u): float(w) for u, w in pairs}
        if any(isinstance(u, float) and u != int(u) for u, _ in pairs):
            raise ValueError("a uid is not a whole number")
        if len(out) != len(pairs):
            raise ValueError("a uid appears twice")
        if not all(np.isfinite(w) and w >= 0 for w in out.values()):
            raise ValueError("weights must be finite and not negative")
    except (TypeError, KeyError, ValueError, OverflowError) as ex:
        raise ValueError("%s: not a weights file (%s)" % (path, ex))
    return out


def dump_weights(m: Metagraph, uid: int, mechanism: Optional[int] = None) -> Dict[str, List]:
    """The weights ``uid`` has on chain, in the form ``load_weights`` reads. The largest is 1."""
    row = m.mechanism(pick_mechanism(m, mechanism)).weights[uid]
    uids = np.flatnonzero(row)
    if not len(uids):
        raise ValueError("uid %d has no weights on chain" % uid)
    return {"uids": uids.tolist(), "weights": [round(float(w), 6) for w in row[uids] / row.max()]}


def _shown(name: str, value: Any) -> str:
    if value is not None and SETTINGS[name] == "split":
        return ",".join("%.4g" % round(x, 6) for x in value)
    if value is None or SETTINGS[name] not in ("share", "part"):
        return str(value)
    return "%.4g" % (value / U16 if SETTINGS[name] == "share" else round(value, 6))


def _split_change(old: Sequence[float], new: Sequence[float]) -> str:
    names = ("burned", "recycled", "owner", "validators", "miners")
    return "emission: " + ", ".join("%s %.4g%%%s" % (n, 100 * a, " -> %.4g%%" % (100 * b) if abs(a - b) > 5e-7 else "")
                                    for n, a, b in zip(names, old, new) if a or b)


def _present(m: Metagraph, name: str) -> Any:
    if name == "emission_split":
        return m.emission_split
    return getattr(m.params, name) if name != "miners_share" else None if m.emission_split is None else m.emission_split[4]


def split_with_miners(split: Sequence[float], share: float) -> List[float]:
    """The owner's split of the emission (burned, recycled, owner, validators, miners) with another part for the miners.

    The owner sets all five parts, so one number does not say where the rest goes. Here, what miners gain comes out of the burned
    part first, then the recycled part, then the validators' and the owner's in proportion. What miners lose is burned.
    """
    burn, recycle, owner, vals, miners = split
    if share > sum(split) + 1e-9:
        raise ValueError("miners_share=%g: at most %.4g here, the rest buys service credits of other subnets" % (share, sum(split)))
    gain = share - miners
    if gain <= 0:
        return [burn - gain, recycle, owner, vals, share]
    part = min(gain, burn)
    burn, gain = burn - part, gain - part
    part = min(gain, recycle)
    recycle, gain = recycle - part, gain - part
    if gain > 0:
        left = max(0.0, 1.0 - gain / (owner + vals)) if owner + vals > 0 else 0.0
        owner, vals = owner * left, vals * left
    return [burn, recycle, owner, vals, share]


def check_settings(m: Metagraph, settings: Sequence[Tuple[str, Any]]) -> Tuple[Metagraph, List[str]]:
    """The subnet with these settings. Refuses what the chain would refuse, and says which ones cannot have an effect."""
    names = dict(settings)
    if len(names) < len(settings):
        raise ValueError("--set names a setting twice: %s" % ", ".join(n for n in names if [k for k, _ in settings].count(n) > 1))
    if names and m.params.consensus_mode is None:
        raise CannotSimulate(TOO_OLD)
    money, split = [n for n in names if n in ("miners_share", "emission_split")], m.emission_split
    p = replace(m.params, **{k: v for k, v in names.items() if k not in money})
    if len(money) > 1:
        raise ValueError("miners_share is a part of emission_split: set one of them")
    if money and split is None:
        raise CannotSimulate("this snapshot does not say how the emission is split; record a new one with `subnetlint snapshot`")
    if "miners_share" in names:
        split = split_with_miners(split, names["miners_share"])
    if "emission_split" in names:
        split = names["emission_split"]
        if split[2] > OWNER_MAX + 1e-9 or split[3] > VALIDATORS_MAX + 1e-9:
            raise ValueError("emission_split: the chain allows the owner at most 33% and validators at most 50%")
    if "activity_cutoff" in names and not p.tempo <= p.activity_cutoff <= 50 * p.tempo:
        raise ValueError("activity_cutoff=%d: the chain allows 1 to 50 epochs, here %d to %d blocks" % (p.activity_cutoff, p.tempo, 50 * p.tempo))
    if ("alpha_low" in names or "alpha_high" in names) and not MIN_ALPHA_LOW <= p.alpha_low <= p.alpha_high:
        raise ValueError("alpha_low has to be at least 0.025 and not above alpha_high (now %.3f and %.3f)" % (p.alpha_low / U16, p.alpha_high / U16))
    idle = [n for n in names if (n in ("alpha_low", "alpha_high", "alpha_steepness") and not (p.liquid_alpha and p.yuma3))
            or (n == "liquid_alpha" and not p.yuma3) or (n not in ("consensus_mode", "miners_share", "emission_split") and p.consensus_mode == "null")]
    notes = ["%s is what the subnet has already" % n for n in names if _present(m, n) == names[n]]
    if "miners_share" in names and names["miners_share"] < m.emission_split[4] - 1e-9:
        notes.append("what miners lose is counted as burned. Owners mostly give it to validators or to themselves instead: to preview that, set all "
                     "parts with emission_split=burned,recycled,owner,validators,miners")
    if "emission_split" in names and sum(split) < 1 - 1e-6:
        notes.append("%.4g%% of the emission is not in the split: it would buy service credits of other subnets" % (100 * (1 - sum(split))))
    if idle:
        need = "Yuma consensus" if p.consensus_mode == "null" else "yuma3 to be on" if not p.yuma3 else "liquid_alpha to be on"
        notes.append("%s changes nothing here: it needs %s" % (" and ".join(idle), need))
    if split is not None and m.emission_split is not None and split[3] < m.emission_split[3] - 1e-9:
        notes.append("this takes from the validators' part. The chain refuses a split that leaves them no more than root's share, which is "
                     "not checked here")
    return replace(m, params=p, emission_split=split), notes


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
    if p.stake_threshold and m.stake[uid] < p.stake_threshold and uid != m.owner_uid:
        notes.append("stake %.0f is below the chain's threshold of %.0f, so its weights do not count" % (m.stake[uid], p.stake_threshold))
    named = int((row > 0).sum())
    if named < min(p.min_allowed_weights, m.n) and not (named == 1 and row[uid] > 0):
        notes.append("only %d uids have weight, the subnet requires %d: the chain would reject this" % (named, p.min_allowed_weights))
    if row[uid] > 0 and uid != m.owner_uid:
        notes.append("weight on the validator's own uid is ignored")
    wait = m.last_update[uid] + p.weights_rate_limit - m.block         # registering counts as well
    if m.last_update[uid] > 0 and wait > 0:
        notes.append("rate limit: uid %d can set weights in %d blocks" % (uid, wait))
    if p.weights_version:
        notes.append("the chain rejects weights with a version_key below %d" % p.weights_version)
    W, lu = m.weights.copy(), m.last_update.copy()
    W[uid], lu[uid] = row / row.sum(), max(m.block, int(m.registered_at.max()) + 1)
    return replace(m, weights=W, last_update=lu), notes


def move_market(m: Metagraph, uid: int, current: Dict[int, float], mechanism: Optional[int] = None,
                known_at: Optional[int] = None) -> Tuple[Metagraph, List[str]]:
    """The subnet as if every voting validator's weights had moved the way ``uid``'s own scoring has moved.

    What is on chain is up to two epochs old, and scores have moved since, for everybody. ``current`` is what the code
    that ``uid`` runs today would submit now; the difference to its weights on chain is the move. Without this, new weights
    are compared with everyone else's old ones, and a perfectly good update looks like a loss of trust.

    Some may have voted more recently than ``uid`` and be part of the way there already. How far is read off their weights
    (the projection on the move), and only the rest is added. Validators that have not voted for more than ``QUIET_EPOCHS``
    epochs, or will be past the activity cutoff at the next one, stay as they are. If ``m`` has been carried forward from an
    earlier state, ``known_at`` is the block of that state: nobody knows who has voted since.
    """
    if m.mechanisms:
        k = pick_mechanism(m, mechanism)
        one, notes = move_market(m.mechanism(k), uid, current, known_at=known_at)
        mechs = list(m.mechanisms)
        mechs[k] = replace(mechs[k], weights=one.weights, last_update=one.last_update)
        return replace(m, mechanisms=mechs, **(dict(weights=one.weights, last_update=one.last_update) if k == 0 else {})), notes
    if not m.weights[uid].any():
        return m, ["uid %d has no weights on chain, so how far scores have moved since the others voted is unknown" % uid]
    now, _ = with_weights(m, uid, current)
    regular = regular_voters(m)
    counts = m.weights.any(axis=1) & (regular | (m.last_update + m.params.activity_cutoff >= next_epoch_block(m)))
    age = (m.block if known_at is None else known_at) - m.last_update
    voting = counts & (regular | (age <= QUIET_EPOCHS * max(m.params.tempo, m.params.weights_rate_limit)))
    W, lu = m.weights.copy(), m.last_update.copy()
    move = now.weights[uid] - m.weights[uid]
    done = np.clip((W[voting] - m.weights[uid]) @ move / max(float(move @ move), 1e-30), 0.0, 1.0)
    moved = np.maximum(W[voting] + (1.0 - done)[:, None] * move, 0.0)
    total = moved.sum(axis=1, keepdims=True)
    W[voting] = np.where(total > 0, moved / np.where(total > 0, total, 1.0), W[voting])
    lu[voting & regular] = now.last_update[uid]
    notes, held = [], m.stake * m.validator_permit * counts
    for who, epochs, then in ((counts & ~voting, QUIET_EPOCHS, "is assumed to keep its weights"),
                              (voting & ~regular, 1, "is assumed to follow the market all the same")):
        who = np.flatnonzero(who & (held > 0))
        part = held[who].sum() / max(held.sum(), 1e-30)
        if part >= 0.05:
            notes.append("%.0f%% of the voting stake (uid %s) has not voted for more than %d epoch%s and %s" % (
                100 * part, ", ".join(map(str, who[np.argsort(-held[who])][:8])), epochs, "s" * (epochs > 1), then))
    return replace(m, weights=W, last_update=lu), notes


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
    null: bool = False                         # does the changed subnet run Null consensus?
    after: Optional[Metagraph] = None          # the subnet with the changed settings
    commands: List[str] = field(default_factory=list)      # the owner's btcli lines that make the change
    acceptance: Optional[Dict[str, Any]] = None            # would the chain take it now, see ``btcli.acceptance``

    def clipped(self) -> List[Tuple[int, float, float]]:
        """Where the new weights lose trust: (uid, weight, consensus) for weights above consensus, largest loss first."""
        if self.weights is None or self.new is None or self.null:
            return []
        c = (self.new.mechanisms[self.mechanism] if self.new.mechanisms else self.new).consensus
        lost = self.weights - c
        return [(int(u), float(self.weights[u]), float(c[u])) for u in np.argsort(-lost, kind="stable") if lost[u] > 0.5 / U16]

    @property
    def result(self) -> EpochResult:
        return self.new or self.base

    def to_dict(self) -> Dict[str, Any]:
        m, r, b = self.metagraph, self.result, self.base
        who = _validators(m, self.uid)
        ss = dict(zip(who, share(m.stake[who])))

        def pair(name: str, u: int) -> Dict[str, float]:
            return {"now": round(float(getattr(b, name)[u]), 6), "changed": round(float(getattr(r, name)[u]), 6)}

        daily, then = m.alpha_per_day(), (self.after or m).alpha_per_day()

        inc = np.flatnonzero((b.incentive > 0) | (r.incentive > 0))
        return {"tool": "subnetlint", "kind": "forecast", "netuid": m.netuid, "name": m.name, "network": m.network, "block": m.block,
                "epoch_block": self.block, "epochs": self.epochs, "changes": self.changes, "notes": self.notes, "uid": self.uid,
                "commands": self.commands, "acceptance": self.acceptance,
                "miner_incentive_moved": round(float(np.abs(r.incentive - b.incentive).sum() / 2), 6),
                "dividends_moved": round(float(np.abs(r.dividends - b.dividends).sum() / 2), 6),
                "alpha_per_day": {"miners": round(daily[0], 1), "validators": round(daily[1], 1)},
                "alpha_per_day_changed": {"miners": round(then[0], 1), "validators": round(then[1], 1)},
                "clipped": [{"uid": u, "weight": round(w, 6), "consensus": round(c, 6)} for u, w, c in self.clipped()],
                "validators": [{"uid": int(u), "hotkey": m.hotkeys[u], "stake_share": round(float(ss[u]), 6),
                                "votes": bool(r.active_stake[u] > 0), "validator_trust": pair("validator_trust", u),
                                "dividends": pair("dividends", u)} for u in who],
                "miners": [{"uid": int(u), "hotkey": m.hotkeys[u], "withheld": u in (m.owner_uids or []),
                            "incentive": pair("incentive", u),
                            "alpha_per_day": {"now": round(daily[0] * float(b.incentive[u]), 3),
                                              "changed": round(then[0] * float(r.incentive[u]), 3)}} for u in sorted(inc, key=lambda u: -r.incentive[u])]}


def _validators(m: Metagraph, uid: Optional[int] = None) -> List[int]:
    """The validators ``scan`` judges, and the one that is asked about, most stake first."""
    return sorted({int(u) for u in m.raters()} | ({uid} if uid is not None else set()), key=lambda u: -m.stake[u])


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
    then, idle = check_settings(m, settings)            # the subnet with the new settings and the old weights
    null = then.null_consensus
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
        notes += with_weights(then, uid, weights, k)[1]
        named = sum(w > 0 for w in weights.values())
        changes.append("uid %d puts weight on %d uid%s%s%s" % (uid, named, "s" * (named != 1),
                                                       " in mechanism %d" % k if m.mechanisms else "",
                                                       " instead of what its current code would set now" if current is not None else ""))
        if current is None and not null:
            notes.append("the other validators' weights are the ones on chain. If scores have moved since, this looks worse than it will "
                         "be; --current FILE (what your current code would set now) corrects for that")
        row = counted(cur.mechanism(k), uid)
    if settings:
        cur = replace(cur, params=then.params, emission_split=then.emission_split)
        notes += idle
        changes += [_split_change(m.emission_split, v) if k == "emission_split" else "%s: %s -> %s" % (k, _shown(k, _present(m, k)), _shown(k, v))
                    for k, v in settings]
        if then.params.yuma3 != m.params.yuma3 and not null:
            notes.append("Yuma counts stake inside the bonds, Yuma3 on top of them. After a switch the old bonds still count until they have "
                         "faded, so the first epochs can differ a lot from what remains: compare --epochs 1 and --epochs 150")
    if m.params.commit_reveal and not null:
        notes.append("commit-reveal is on: new weights count once they are revealed, an epoch later or more, and what others have "
                     "committed and not revealed is not included")
    if m.mechanisms:
        notes.append("the subnet has %d mechanisms; all numbers are blended by their share of emission: %s"
                     % (len(m.mechanisms), ", ".join("%.4g%%" % (100 * s) for s in m.mechanism_split)))
    elif (m.params.mechanisms or 1) > 1:
        notes.append("the subnet has %d mechanisms and this snapshot has the data of the first only; record a new one" % m.params.mechanisms)
    split = [("emission_split", then.emission_split)] if any(n in ("miners_share", "emission_split") for n, _ in settings) else []
    rest = [(n, v) for n, v in settings if n not in ("miners_share", "emission_split") and (then.params.liquid_alpha or n not in ("alpha_low", "alpha_high"))]
    rest.sort(key=lambda s: s != ("liquid_alpha", True))    # the chain takes alpha_low and alpha_high only after this one
    commands = [btcli.command_for(m, n, v) for n, v in split + rest]
    if split and commands[0] is None:
        notes.append("the subnet gives part of its emission to other subnets, and which ones is not read here, so there is no btcli line for this split")
    return Forecast(m, next_epoch_block(m) + (epochs - 1) * m.params.tempo, base, run_epochs(cur, epochs) if changes else None,
                    changes, notes, uid, epochs, row, k, null, cur, [c for c in commands if c])


def render_forecast(fc: Forecast, limit: int = 12) -> str:
    from .report.text import _t, line_width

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
    L += ["change: " + c for c in fc.changes]
    if fc.acceptance:
        L += textwrap.wrap(btcli.describe(fc.acceptance), line_width(), subsequent_indent="       ")
    L += [x for n in fc.notes for x in textwrap.wrap("note: " + n, line_width(), subsequent_indent="      ")]
    if changed:
        mine = next((v for v in d["validators"] if v["uid"] == fc.uid), None)
        if mine:
            t, v, pot = mine["validator_trust"], mine["dividends"], d["alpha_per_day"]["validators"]
            L.append("effect on uid %d: trust %.3f -> %.3f, dividends %.2f%% -> %.2f%%%s" % (
                fc.uid, t["now"], t["changed"], 100 * v["now"], 100 * v["changed"],
                " (%+.0f%%)" % (100 * (v["changed"] / v["now"] - 1)) if v["now"] > 0 else ""))
            if pot >= 1:
                L.append("the dividends are a share of about {:,.0f} alpha a day for all validators and their stakers".format(pot))
        L.append("%.1f%% of incentive and %.1f%% of dividends move to other uids" % (100 * d["miner_incentive_moved"], 100 * d["dividends_moved"]))
        if d["alpha_per_day"] != d["alpha_per_day_changed"]:
            L.append("alpha a day: " + ", ".join("%s {:,.0f} -> {:,.0f}".format(d["alpha_per_day"][k], d["alpha_per_day_changed"][k]) % who
                                                 for k, who in (("miners", "all miners"), ("validators", "validators and their stakers"))))
        cut = [c for c in fc.clipped() if c[1] - c[2] >= 0.0005]             # what shows as 0.000 explains nothing
        if mine and cut and mine["validator_trust"]["changed"] < 0.95:
            L += ["", "WEIGHTS ABOVE CONSENSUS (what is above does not count, and is what lowers trust)"] + ["  " + x for x in _t(cut[:5], [
                ("uid", lambda r: str(r[0])), ("hotkey", lambda r: m.hotkeys[r[0]][:10] + ".."), ("yours%", lambda r: "%.2f" % (100 * r[1])),
                ("consensus%", lambda r: "%.2f" % (100 * r[2])), ("trust lost", lambda r: "%.3f" % (r[1] - r[2])),
                ("", lambda r: "the owner's uid: a vote to burn" if r[0] in (m.owner_uids or []) else "")])]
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
        miners = sorted(miners, key=lambda r: (-abs(r["incentive"]["changed"] - r["incentive"]["now"]),
                                               -abs(r["alpha_per_day"]["changed"] - r["alpha_per_day"]["now"])))
    L += ["", "INCENTIVE (%s)" % ("largest changes" if changed else "top uids")] + ["  " + x for x in _t(miners[:limit], [
        ("uid", mark), ("hotkey", lambda r: r["hotkey"][:10] + ".."), ("incentive%", cell("incentive", 100, "%.2f")),
        *([("alpha/day", cell("alpha_per_day", 1, "%.1f"))] if m.alpha_per_block and m.emission_split else []),
        ("", lambda r: "burned/recycled" if r["withheld"] else "")])]
    if fc.commands and fc.acceptance is None:
        L += ["", "TO MAKE THIS CHANGE (as the subnet's owner)"] + ["  " + c for c in fc.commands]
    return "\n".join(x.rstrip() for x in L) + "\n"
