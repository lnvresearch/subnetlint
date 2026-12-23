"""How good are forecasts on this subnet? Repeat past weight updates with only what was known before, and compare.

For every validator that changed its weights for an epoch, the forecast starts from the state before those weights could be
submitted: one epoch earlier, or with commit-reveal as many more as the chain keeps weights hidden. It gets the validator's
new weights, and nothing else from later, except this: a user knows what their current code would submit now, and history
does not record that. The weights another validator submitted at the time stand in for it. That one is picked by what was on
chain beforehand, in consensus (trust of 0.9 or more) and with as little stake as possible, so that it does not decide the
outcome itself.

That makes the test easier than real use in one way: if a validator set the very weights its stand-in set, "no loss" is right
almost by construction. ``overlap`` says how much of the two is the same, and the summary counts those updates separately.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .chain import Client, UnknownSubnet, dec_int, dec_param, fetch_metagraph, netuid_key, pinned
from .forecast import move_market, with_weights
from .metrics.stats import share
from .model import Metagraph
from .sim.epoch import run_epochs, step

MOVED = 0.005           # a smaller change of weights is not an update
SAME = 0.999            # weights that overlap this much are the same weights
FALL = 0.2              # a loss of trust worth warning about


def _row(m: Metagraph, uid: int) -> Dict[int, float]:
    return {int(u): float(m.weights[uid, u]) for u in np.flatnonzero(m.weights[uid])}


def cannot_compare(before: Metagraph, after: Metagraph) -> str:
    """Why nothing can be said about these two epochs, or an empty string."""
    if before.null_consensus or after.null_consensus:
        return "Null consensus: one validator decides, and there is no trust to lose"
    if before.n != after.n:
        return "the number of uids changed from %d to %d" % (before.n, after.n)
    return ""


def _updated(before: Metagraph, after: Metagraph) -> List[int]:
    """Validators that changed their weights between the two states."""
    return [int(u) for u in after.raters()
            if before.hotkeys[u] == after.hotkeys[u] and before.validator_permit[u] and before.weights[u].any()
            and after.weights[u].any() and np.abs(before.weights[u] - after.weights[u]).sum() / 2 >= MOVED]


def compare(before: Metagraph, after: Metagraph, hidden: int = 0) -> List[Dict[str, Any]]:
    """Forecast the weight updates between two epochs of the same subnet, with ``hidden`` more epochs in between.

    An update is left out if no other validator can stand in: none in consensus changed its weights as well.
    """
    if cannot_compare(before, after):
        return []
    then = before
    for _ in range(hidden):             # until they are revealed, the old weights count
        then, _ = step(then)
    stakes = share(after.stake * after.validator_permit)
    updated = _updated(before, after)
    out = []
    for u in updated:
        others = [v for v in updated if v != u and before.validator_trust[v] >= 0.9]
        if not others:
            continue
        ref = min(others, key=lambda v: after.stake[v])
        start, _ = move_market(then, ref, _row(after, ref), known_at=before.block)
        aware = run_epochs(with_weights(start, u, _row(after, u))[0])
        plain = run_epochs(with_weights(then, u, _row(after, u))[0])
        out.append({"epoch_block": after.block, "from_block": before.block, "uid": u, "hotkey": after.hotkeys[u],
                    "stake_share": round(float(stakes[u]), 6), "reference_uid": ref,
                    "overlap": round(float(np.minimum(after.weights[u], after.weights[ref]).sum()), 6),
                    **{name: {"before": round(float(getattr(before, name)[u]), 6), "forecast": round(float(getattr(aware, name)[u]), 6),
                              "without_current": round(float(getattr(plain, name)[u]), 6), "actual": round(float(getattr(after, name)[u]), 6)}
                       for name in ("validator_trust", "dividends")}})
    return out


def backtest(netuid: int, epochs: int = 3, block: Optional[int] = None, client: Optional[Client] = None,
             progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Compare forecasts with what happened in the last ``epochs`` epochs up to ``block`` (default: now)."""
    if epochs < 1:
        raise ValueError("epochs must be at least 1")
    c, at, _ = pinned(client or Client(), block)
    key = netuid_key("LastEpochBlock", netuid)
    hidden = 0
    if dec_param("CommitRevealWeightsEnabled", c.one(netuid_key("CommitRevealWeightsEnabled", netuid), at), 1):
        hidden = dec_int(c.one(netuid_key("RevealPeriodEpochs", netuid), at), 8) or 1
    states: List[Metagraph] = []
    for i in range(epochs + 1 + hidden):
        last = dec_int(c.one(key, at), 8)
        if not last:
            raise UnknownSubnet("subnet %d does not exist or has not run enough epochs" % netuid)
        if progress:
            progress("reading epoch at block %d (%d of %d)" % (last, i + 1, epochs + 1 + hidden))
        c, at, _ = pinned(c, last)
        states.append(fetch_metagraph(netuid, client=c, at=at))
        if states[-1].mechanisms:
            raise ValueError("subnet %d has several mechanisms; backtest covers subnets with one" % netuid)
        if i == 0 and states[0].null_consensus:
            raise ValueError("subnet %d runs Null consensus: one validator decides, and there is no trust to forecast" % netuid)
        c, at, _ = pinned(c, last - 1)
    rows, skipped, changed = [], [], 0
    for i in range(epochs):
        why = cannot_compare(states[i + 1 + hidden], states[i])
        if why:
            skipped.append({"epoch_block": states[i].block, "reason": why})
        else:
            changed += len(_updated(states[i + 1 + hidden], states[i]))
        rows += compare(states[i + 1 + hidden], states[i], hidden)
    return {"tool": "subnetlint", "kind": "backtest", "netuid": netuid, "name": states[0].name, "network": states[0].network,
            "epoch_blocks": [m.block for m in states[:epochs]], "epochs_ahead": 1 + hidden, "updates": rows, "skipped": skipped,
            "without_stand_in": changed - len(rows),
            "trust_within_0.05": within(rows), "trust_within_0.05_own_weights": within([r for r in rows if r["overlap"] < SAME]),
            "falls": falls(rows)}


def within(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    """On how many updates trust came out within 0.05 of each way to foresee it. ``no_change``: the trust before."""
    t = [r["validator_trust"] for r in rows]
    return dict({name: sum(abs(x[k] - x["actual"]) <= 0.05 for x in t)
                 for name, k in (("forecast", "forecast"), ("without_current", "without_current"), ("no_change", "before"))}, of=len(t))


def falls(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    """Losses of more than 0.2 trust: how many happened, how many of them were forecast, and how many were forecast wrongly."""
    t = [(r["validator_trust"]["before"] - r["validator_trust"]["actual"] > FALL,
          r["validator_trust"]["before"] - r["validator_trust"]["forecast"] > FALL) for r in rows]
    return {"happened": sum(a for a, _ in t), "foreseen": sum(a and f for a, f in t), "false_alarms": sum(f and not a for a, f in t)}


def render_backtest(d: Dict[str, Any]) -> str:
    from .report.text import _t

    ahead = d["epochs_ahead"]
    L = ["subnet %d%s (%s)  %d epoch%s up to block %d, each forecast from the state %d epoch%s earlier" % (
        d["netuid"], d["name"] and " " + d["name"], d["network"], len(d["epoch_blocks"]), "s" * (len(d["epoch_blocks"]) != 1),
        d["epoch_blocks"][0], ahead, "s" * (ahead != 1))]
    rows = d["updates"]
    skipped = ["epoch at block %d left out: %s" % (s["epoch_block"], s["reason"]) for s in d["skipped"]]
    if d["without_stand_in"]:
        skipped.append("%d more update%s left out: no other validator in consensus changed its weights for that epoch, so none could stand in"
                       % (d["without_stand_in"], "s" * (d["without_stand_in"] != 1)))
    if not rows:
        return "\n".join(L + skipped + ["Nothing to compare: no validator updated its weights while another one in consensus did too."]) + "\n"

    def three(name: str, fmt: str, scale: float) -> Callable[[Dict[str, Any]], str]:
        return lambda r: "  ".join(fmt % (scale * r[name][k]) for k in ("before", "forecast", "actual"))

    L += ["", *("  " + x for x in _t(rows, [
        ("epoch", lambda r: str(r["epoch_block"])), ("uid", lambda r: str(r["uid"])), ("stake%", lambda r: "%.1f" % (100 * r["stake_share"])),
        ("trust before/forecast/actual", three("validator_trust", "%.3f", 1)),
        ("dividend% before/forecast/actual", three("dividends", "%5.2f", 100)), ("stand-in", lambda r: "uid %d" % r["reference_uid"]),
        ("same%", lambda r: "%.0f" % (100 * r["overlap"]))]))]
    near, own, f = d["trust_within_0.05"], d["trust_within_0.05_own_weights"], d["falls"]
    L += ["", "Trust came out within 0.05 of the forecast on %d of %d updates; %d of %d where the weights were not the stand-in's own."
          % (near["forecast"], near["of"], own["forecast"], own["of"]),
          "Without knowing what current code would submit (no --current): %d of %d. Guessing that nothing changes: %d of %d."
          % (near["without_current"], near["of"], near["no_change"], near["of"]),
          "Falls of more than 0.2: %d happened, %d of them forecast, %d false alarm%s."
          % (f["happened"], f["foreseen"], f["false_alarms"], "s" * (f["false_alarms"] != 1)),
          "stand-in: the validator whose weights played the part of the current code; same%: how much of the new weights is like its"]
    return "\n".join(x.rstrip() for x in L + skipped) + "\n"
