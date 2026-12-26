#!/usr/bin/env python3
"""Write the data of the browser page docs/try/ from saved snapshots.

    subnetlint survey --block 9785384 --save-dir snaps/ && python tools/webdemo.py snaps/ --time 1798029060
    python tools/webdemo.py snaps/ --time 1798029060 --only 5,40,57,60 -o docs/try/fixed       # the examples, which stay as they are

tools/refresh.py does the same every day with new data, for the published page only.

One small file per subnet: what the epoch calculation needs, as recorded, and what ``subnetlint scan`` found, in plain words.
``pack`` leaves out what the calculation never reads (weights without a vote, stake that does not count); ``unpack`` turns a
file of the page back into a subnet, and this program stops if that subnet does not give the same results as the snapshot.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np

from subnetlint.findings import RULES, Finding, sev_rank
from subnetlint.forecast import forecast
from subnetlint.lint import Report, lint
from subnetlint.model import Mechanism, Metagraph, Params, load_snapshot

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, os.pardir, "docs", "try", "data")
FIELDS = ("incentive", "dividends", "validator_trust", "consensus", "active_stake")
PARAMS = ("tempo", "activity_cutoff", "weights_rate_limit", "commit_reveal", "consensus_mode", "kappa", "yuma3", "bonds_penalty",
          "bonds_moving_avg", "liquid_alpha", "liquid_alpha_mode", "alpha_low", "alpha_high", "alpha_steepness", "stake_threshold")
USUAL = 0.41                      # the miners' part of the emission unless the owner changes it (0.41000229 on chain)
NOTHING = "none"                  # the code of a subnet without findings
UNIT = 1e8                        # weights in a snapshot have eight decimals

# Which finding a visitor reads first, among those of the same severity.
FIRST = ["SL106", "SL104", "SL102", "SL105", "SL201", "SL101", "SL103", "SL301"]


# ---- the subnet as the calculation needs it -----------------------------------------------------------------------------

def _rows(a: np.ndarray, rows: List[int], unit: float) -> Dict[str, List[List[int]]]:
    out = {}
    for i in rows:
        j = np.flatnonzero(a[i])
        if len(j):
            out[str(i)] = [j.tolist(), [int(round(x * unit)) for x in a[i, j].tolist()]]
    return out


def _full(rows: Dict[str, List[List[int]]], n: int, unit: float) -> np.ndarray:
    a = np.zeros((n, n))
    for i, (j, v) in rows.items():
        a[int(i), j] = np.asarray(v, dtype=float) / unit
    return a


def pack(m: Metagraph) -> Dict[str, Any]:
    """What an epoch reads, for the uids it reads it from: those whose votes or bonds count."""
    votes = m.validator_permit.copy()
    if m.owner_uid is not None:
        votes[m.owner_uid] = True
    if m.null_consensus:
        votes[int(np.argmax(m.stake))] = True
    layers = m.mechanisms or [m]
    keep = np.flatnonzero(votes | np.any([x.bonds.any(axis=1) for x in layers], axis=0)).tolist()
    stake = m.stake if m.null_consensus else np.where(votes, m.stake, 0.0)
    named = sorted(set(m.raters().tolist()) | set(np.flatnonzero(np.any([x.weights[votes].any(axis=0) for x in layers], axis=0)).tolist()))
    return {
        "netuid": m.netuid, "name": m.name, "block": m.block, "n": m.n, "last_epoch": m.last_epoch, "pending_epoch": m.pending_epoch,
        "owner_uid": m.owner_uid, "owner_uids": m.owner_uids or [], "params": {k: getattr(m.params, k) for k in PARAMS},
        "emission_split": m.emission_split, "alpha_per_block": m.alpha_per_block, "raters": m.raters().tolist(),
        "permit": np.flatnonzero(m.validator_permit).tolist(), "stake": {str(u): float(stake[u]) for u in np.flatnonzero(stake)},
        "registered_at": m.registered_at.tolist(), "split": m.mechanism_split,
        "mechanisms": [{"weights": _rows(x.weights, np.flatnonzero(votes).tolist(), UNIT), "bonds": _rows(x.bonds, keep, 1),
                        "last_update": {str(u): int(x.last_update[u]) for u in keep},
                        "consensus": {str(u): float(x.consensus[u]) for u in np.flatnonzero(x.consensus)}} for x in layers],
        "keys": {str(u): m.hotkeys[u][:10] for u in named},
    }


def unpack(d: Dict[str, Any]) -> Metagraph:
    """The page's data as a subnet again. Only the calculation can use it: what the chain paid out is not in there."""
    n, zero = d["n"], np.zeros(d["n"])

    def per_uid(x: Dict[str, float], kind: Any = float) -> np.ndarray:
        a = np.zeros(n, dtype=kind)
        for u, v in x.items():
            a[int(u)] = v
        return a

    mechs = [Mechanism(_full(x["weights"], n, UNIT), per_uid(x["last_update"], np.int64), zero, per_uid(x["consensus"]), _full(x["bonds"], n, 1))
             for x in d["mechanisms"]]
    permit = np.zeros(n, dtype=bool)
    permit[d["permit"]] = True
    one = mechs[0]
    return Metagraph(
        netuid=d["netuid"], block=d["block"], hotkeys=[d["keys"].get(str(u), "") for u in range(n)], stake=per_uid(d["stake"]), incentive=zero,
        dividends=zero, emission=zero, validator_trust=zero, consensus=one.consensus, validator_permit=permit, active=permit,
        last_update=one.last_update, registered_at=np.asarray(d["registered_at"], dtype=np.int64), weights=one.weights, axons=[None] * n,
        bonds=one.bonds, owner_uid=d["owner_uid"], owner_uids=d["owner_uids"], last_epoch=d["last_epoch"], pending_epoch=d["pending_epoch"],
        mechanisms=mechs if len(mechs) > 1 else [], mechanism_split=d["split"], params=Params(**d["params"]), name=d["name"],
        emission_split=d["emission_split"], alpha_per_block=d["alpha_per_block"])


def choices(p: Params) -> List[Tuple[Tuple[str, Any], ...]]:
    """The rules a visitor can choose on the page: the subnet's own (nothing set), then the others."""
    out: List[Tuple[Tuple[str, Any], ...]] = [()]
    if p.consensus_mode == "null":
        # Null can only be left. A Yuma subnet cannot be switched to Null: that pays by all stake, and the page has the voters' only.
        return out + [(("consensus_mode", "yuma"),) + ((("yuma3", y),) if y != p.yuma3 else ()) for y in (False, True)]
    return out + [(("yuma3", not p.yuma3),)]


# ---- what is wrong, in plain words ----------------------------------------------------------------------------------------

def _n(x: float) -> str:
    return "{:,.0f}".format(x)


def _pct(x: float) -> str:
    """Nearly all is never shown as 100%, and nearly nothing never as 0%."""
    p = 100 * x
    return ("%.0f%%" % p if p == 0 or p > 100 - 1e-6 else "more than 99%" if p >= 99.5 else "%.0f%%" % p if p >= 9.95 else
            "%.1f%%" % p if p >= 0.095 else "less than 0.1%")


def _days(blocks: int) -> str:
    minutes = blocks / 5
    return "%s days" % _n(minutes / 1440) if minutes >= 2880 else "%.0f hours" % (minutes / 60) if minutes >= 120 else "%.0f minutes" % minutes


def _many(k: int, one: str, more: Optional[str] = None) -> str:
    return "%s %s" % (_n(k), one if k == 1 else more or one + "s")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def plain(f: Finding, m: Metagraph, votes: np.ndarray) -> Tuple[str, str, str]:
    """(headline, the numbers behind it, what to change) for one finding. ``votes``: each uid's share of the stake that still votes."""
    d, code, miners, k = f.data, f.code, m.miners(), len(f.uids)
    earned, pay = m.earned(), m.alpha_per_day()[0]
    earning = int((earned[miners] > 0).sum())
    net = float(earned[miners].sum() / earned.sum()) if earned.sum() > 0 else 0.0       # what of the miners' part reaches miners
    aside = m.emission_split[4] if m.emission_split else USUAL
    paid = aside >= 0.0005
    part = m.mechanism_split[d["mechanism"]] if "mechanism" in d else 1.0
    where = " in the contest with %s of the pay" % _pct(part) if "mechanism" in d and part < 0.9995 else ""
    uid = f.uids[0] if f.uids else None
    v = m.raters()
    stake = m.stake / max(float(m.stake[v].sum()), 1e-30)

    if code == "SL106":
        burned = "%s of the new tokens are burned or recycled before anybody is paid." % _pct(d["burned"]) if d["burned"] >= 0.005 else ""
        fix = ("Owner: if this is on purpose, say so where miners look; if not, raise the miners' share. "
               "Miners: ask before you pay to register.")
        if not paid and earning:
            per_day = USUAL * (m.alpha_per_block or 0) * 7200
            few = " Only %s of %s miners still have a score, so the subnet may be parked." % (_n(earning), _n(len(miners))) if earning < 0.05 * len(miners) else ""
            return ("Miners' scores pay nothing here.",
                    "The owner has set the miners' share of new tokens to 0%% (default: 41%%). %s still %s a score that normally means pay. Here it pays "
                    "0 alpha a day; with the default it would pay about %s.%s" % (
                        _many(earning, "miner"), "has" if earning == 1 else "have", _n(per_day * net), few), fix)
        if not paid:
            return ("Nothing is set aside for miners.", ("The owner has set the miners' share of new tokens to 0%% (default: 41%%), and no miner "
                    "has a score. %s" % burned).strip(), fix)
        if d["missing"] <= 0.05:
            return "%s of the new tokens never reach anybody." % _pct(d["burned"]), "They are burned or recycled before anybody is paid.", fix
        return ("Only %s of the new tokens are set aside for miners." % _pct(aside),
                ("The default is 41%%. This is about %s alpha a day for all miners together. %s %s" % (
                    _n(pay), "%s of it goes elsewhere (see the next findings), so %s of the new tokens reach miners." % (_pct(1 - net), _pct(aside * net))
                    if net < 0.995 else "", burned)).replace("  ", " ").strip(), fix)
    if code == "SL104":
        own, kept, mine = d["withheld"], d["share"] - d["withheld"], [u for u in f.uids if u in (m.owner_uids or [])]
        nums = []
        if own > 0:
            nums.append("%s lands on %s, and the chain burns or recycles it%s." % (
                _cap(_pct(own)), "the owner's own uid %d" % mine[0] if len(mine) == 1 else "the owner's own uids",
                ": about %s alpha a day" % _n(own * pay) if own * pay >= 1 else ""))
        if kept >= 0.005:
            nums.append("%s goes to other validators." % _cap(_pct(kept)))
        nums.append("%s." % _many(earning, "miner %s" % ("earns something" if paid else "has a score"),
                                  "miners %s" % ("earn something" if paid else "have a score")) if earning else
                    "No miner %s." % ("earns anything" if paid else "has a score"))
        return _cap("%s of the miners' %s never reaches a miner." % (_pct(d["share"]), "pay" if paid else "score")), " ".join(nums), (
            "Burning can be a deliberate choice: then publish how long it will last. If it is not, check which validators vote for the owner.")
    if code == "SL105":
        return ("One validator alone decides what miners earn%s." % where,
                "This subnet runs Null consensus: only the votes of uid %d count, and nobody can correct them. It last voted %s (%s) ago%s."
                % (uid, _many(d["age_blocks"], "block"), _days(d["age_blocks"]), where),
                "Tell miners who sets the votes, or switch the subnet back to Yuma consensus, where several validators count.")
    if code == "SL201":
        age = _days(d["max_age_blocks"])
        if m.null_consensus:
            return ("%s decided by votes that are %s old." % ("Pay is" if part == 1 else _cap("%s of the pay is" % _pct(part)), age),
                    "Uid %d is the only validator that counts, and its last vote%s is %s blocks old. Those votes still decide what miners earn%s."
                    % (uid, where, _n(d["max_age_blocks"]), " there" if where else "" if earning else ": at the moment, nothing"), "Restart that validator, or let another one decide.")
        return ("%s with %s of the stake %s stopped voting%s." % ("One validator" if k == 1 else "%d validators" % k, _pct(d["stake_share"]),
                                                                  "has" if k == 1 else "have", where),
                "%s silent for %s. After %s without a vote a validator no longer counts, and its pay%s runs out." % (
                    "It has been" if k == 1 else "The longest has been", age, _days(m.params.activity_cutoff), " there" if where else ""),
                "Whoever runs %s should check that the validator is up and that sending weights does not fail." % ("it" if k == 1 else "them"))
    if code == "SL101":
        top, few = d["top1_share"], d["nakamoto"]
        fix = "Get stake delegated to more validators, or say openly that %s." % ("one party decides" if few == 1 else "a few parties decide")
        first = int(np.argmax(votes))
        most = float(votes[first])
        alone = " Of the stake that still votes, uid %d alone has %s%s." % (first, "just over " if most < 0.505 else "", _pct(most)) if most > 0.5 else ""
        gone = [u for u in f.uids if votes[u] <= 0]          # who holds the stake, but has no say any more
        if few == 1:
            if gone:
                return ("One validator holds more than half of the stake, but has stopped voting.",
                        "Uid %d has %s of the validator stake. Its votes no longer count.%s" % (uid, _pct(top), alone), fix)
            return ("One validator has more say than all others together.",
                    "Uid %d holds %s of the validator stake. Above half, no miner can get a higher vote than this one validator gives: whatever the others "
                    "give on top is cut off." % (uid, _pct(top)), fix)
        return ("%s validators %s." % ({2: "Two", 3: "Three"}.get(few, str(few)),
                                       "hold more than half of the stake" if gone else "have more say than all others together"),
                "%s the largest has %s.%s%s" % (
                    "Of the validator stake," if gone else "They hold more than half of the validator stake;", _pct(top),
                    " But the votes of uid %s no longer count." % " and ".join(map(str, gone)) if gone else "", alone), fix)
    if code == "SL102":
        first = float(earned[uid] / earned.sum())
        return (("One miner has %s of the miners' score." if not paid else "One miner takes %s of what all miners get.") % _pct(d["top1_share"]) if d["top1_share"] > 0.25 else
                "Only %s." % _many(earning, "miner earns anything", "miners earn anything"),
                "Uid %d is the largest, and %s of %s miners %s a share above zero.%s%s" % (
                    uid, _n(d["earners"]), _n(len(miners)), "has" if d["earners"] == 1 else "have",
                    " Counting what goes to the owner's uid as well, it is %s of the total." % _pct(first) if net < 0.995 else "",
                    "" if paid else " All of these shares pay nothing at the moment."),
                "Look at the scoring: curves where the winner takes all, or scores that all hit the maximum, lead to this. It can also be the design.")
    if code == "SL103":
        held = float(stake[uid])
        return (_cap("One validator gets %s of the validators' pay." % _pct(d["top1_share"])), "It is uid %d, with %s of the validator stake.%s" % (
            uid, _pct(held), " When the pay is well above the stake, the others are usually cut down or have stopped voting."
            if d["top1_share"] >= held + 0.05 else ""), "Check whether the other validators run the current version and vote every epoch.")
    if code == "SL202":
        return ("%s slow to vote%s." % ("One validator is" if k == 1 else "%d validators are" % k, where),
                "%s more than %s old, and an epoch takes %s. %s the stake." % (
                    "Its last vote is" if k == 1 else "Their last votes are", _days(3 * m.params.tempo), _days(m.params.tempo),
                    "It holds %s of" % _pct(d["stake_share"]) if k == 1 else "Together they hold %s of" % _pct(d["stake_share"])), "Vote at least once per epoch.")
    if code == "SL203":
        return ("%s without a vote%s." % ("One validator" if k == 1 else "%d validators" % k, where),
                "%s allowed to vote and %s stake (%s of the total), but no weights set." % (
                    "It is" if k == 1 else "They are", "has" if k == 1 else "have", _pct(d.get("stake_share", 1.0))),
                "Check that the validator runs and that sending weights does not fail unnoticed.")
    if code == "SL204":
        return ("%s with most of the others." % ("One validator disagrees" if k == 1 else "%d validators disagree" % k),
                "At most half of what uid %s vote%s for finds a majority. The rest does not count and costs pay (trust %s, where 1 is full agreement)." % (
                    ", ".join(map(str, f.uids)), "s" if k == 1 else "", ", ".join("%.2f" % x for x in d["vtrust"])),
                "Compare the scoring code with the others': an old version or randomness in the scoring is the usual cause.")
    if code == "SL206":
        single, same = "single target" in f.message, "uniform" in f.message
        does = "s" if k == 1 else ""
        what = "put%s all weight on a single uid" % does if single and not same else "give%s every miner the same weight" % does if same and not single else \
            "do%s not tell miners apart" % ("es" if k == 1 else "")
        return ("%s %s%s." % ("One validator" if k == 1 else "%d validators" % k, what, where),
                "%s %s of the validator stake. Such votes say little about who does good work." % ("It holds" if k == 1 else "Together they hold", _pct(d["stake_share"])),
                "Look at the scoring step. On a subnet where only the best miner is paid this is normal.")
    if code == "SL301":
        held = d.get("identical_stake_share", d["stake_share"] if d["min_cosine"] >= 0.999 else 0.0)
        same = len(d.get("identical_uids", f.uids)) if held else 0
        return ("%d validators cast practically the same votes%s." % (same, where) if same else "%d validators vote very much alike%s." % (k, where),
                "Together they hold %s of the validator stake. This can be copying, one party with several validators, "
                "one shared scoring service, or scoring that gives everybody the same result."
                % _pct(held or d["stake_share"]),
                "Check whether each of them does its own scoring. If not: %s checks that differ per validator." % (
                    "add" if m.params.commit_reveal else "turn on commit-reveal, so that votes cannot be copied, and add"))
    if code == "SL401":
        old = int((m.age()[miners] >= m.params.immunity_period).sum())
        return (_cap("%s of the established miners earn nothing." % _pct(d["count"] / old)), "%s of the %s past their protection period %s no share of the pay."
                % (_n(d["count"]), _many(old, "miner"), "has" if d["count"] == 1 else "have"),
                "Check whether the scoring leaves newcomers no chance, or whether the miner software does not work for them. "
                "If only the best few are meant to be paid, this is the design.")
    if code == "SL402":
        return ("Many places change hands: %s of all uids are new." % _pct(d["share"]), "They are still inside the protection period of %s blocks (%s)."
                % (_n(m.params.immunity_period), _days(m.params.immunity_period)), "Compare the protection period and the price of registering with how long scoring takes.")
    if code == "SL404":
        return ("Many miner places behind few addresses.", "%s %s miner places, which together get %s of what all miners get." % (
            _many(d["groups"], "network address serves", "network addresses serve"), _n(d["slots"]), _pct(min(1.0, d["incentive_share"] / net) if net else 0.0)),
            "If the subnet counts on independent miners, limit places per address. Hosting many behind one address can be legitimate.")
    if code == "SL405":
        hidden = sum(1 for u in miners if earned[u] > 0 and not m.axons[u])
        return ("%s no address on record." % _many(hidden, "miner that earns has", "miners that earn have"), "So validators do not reach %s through an address on the chain." % (
            "it" if hidden == 1 else "them"), "For information. Normal if miners hand in their work in another way.")
    if code == "SL501":
        return ("Votes can be read before they count.", "Commit-reveal is off%s.%s" % (
            ", and some validators already vote alike" if f.severity == "medium" else "",
            " While only one validator decides, there is little to gain from copying." if m.null_consensus else ""),
                "Owner: turn on commit-reveal, which hides votes until they can no longer be copied.")
    if code == "SL503":
        return ("Validators may not vote every epoch.", "They have to wait %s blocks between votes, and an epoch has %s." % (_n(m.params.weights_rate_limit), _n(m.params.tempo)),
                "Owner: lower the waiting time (weights_rate_limit) to one epoch.")
    if code == "SL504":
        return ("New miners can be thrown out before they are scored.", "They are protected for %s, and an epoch has %s." % (
            _many(m.params.immunity_period, "block"), _n(m.params.tempo)), "Owner: raise the protection period (immunity_period).")
    if code == "SL601":
        return ("%s far less than %s stake suggests." % (("One validator earns", "its") if k == 1 else ("%d validators earn" % k, "their")),
                "Uid %s: less than a quarter of the pay that goes with the stake." % ", ".join(map(str, f.uids)), "Compare its votes with those of the majority.")
    if code == "SL701":
        days = int(m.age().max()) // 7200
        return ("Nobody votes here%s." % (" yet" if days < 30 else ""), "No validator that may vote has set any weights, so there is nothing to pay miners by. The subnet's first uid registered %s ago." % (
            _days(int(m.age().max()))), "Owner: get a validator to vote. Miners: there is nothing to earn before that.")
    if code == "SL702":
        shares = d.get("split", [])
        paying = sum(1 for x in shares if x > 0)
        return ("The miners' pay is split over %d separate contests." % len(shares) if paying == len(shares) else
                "The subnet has %d separate contests, and %d of them pay%s." % (len(shares), paying, "s" if paying == 1 else ""),
                "Their shares of the pay: %s." % ", ".join(_pct(x) for x in shares),
                "For information. Validators have to vote in each one that pays.")
    return RULES[code].title + ".", f.message, RULES[code].fix


def flows(m: Metagraph) -> Optional[Dict[str, float]]:
    """Where the subnet's new alpha ends up, as shares of all of it. ``unearned``: set aside for miners, and no uid has incentive."""
    if m.emission_split is None:
        return None
    burn, recycle, owner, vals, aside = m.emission_split
    earned = m.earned()
    tot, own = float(earned.sum()), m.owner_uids or []
    net, held = (float(earned[m.miners()].sum()) / tot, float(earned[own].sum()) / tot) if tot > 0 else (0.0, 0.0)
    kept = max(0.0, 1.0 - net - held) if tot > 0 else 0.0
    out = {"miners": aside * net, "validators": vals + aside * kept, "owner": owner, "burned": burn + recycle + aside * held,
           "elsewhere": m.emission_elsewhere, "unearned": aside if tot <= 0 else 0.0}
    return {k: round(v, 6) for k, v in out.items()}


def findings(rep: Report, votes: np.ndarray) -> List[Dict[str, str]]:
    null = rep.metagraph.null_consensus
    order = sorted(rep.findings, key=lambda f: (-sev_rank(f.severity), not (null and f.code == "SL201"), FIRST.index(f.code) if f.code in FIRST else len(FIRST), f.code))
    out = []
    for f in order:
        head, nums, fix = plain(f, rep.metagraph, votes)
        out.append({"code": f.code, "severity": f.severity, "head": head, "numbers": nums, "fix": fix})
    return out or [{"code": NOTHING, "severity": "info", "head": "Nothing found here.", "numbers": "None of the %d rules has anything to report." % len(RULES),
                    "fix": "nothing."}]


# ---- files ----------------------------------------------------------------------------------------------------------------

def dump(x: Any) -> str:
    return json.dumps(x, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def read(path: str) -> Any:
    """The JSON inside one of the page's data files, ``subnetlintData(...);``."""
    with open(path, encoding="ascii") as fh:
        found = re.fullmatch(r"subnetlint(?:Data|Index)\((.*)\);\n", fh.read(), re.S)
    if not found:
        raise ValueError("%s is not a data file of the page" % path)
    return json.loads(found.group(1))


def same_results(a: Metagraph, b: Metagraph) -> None:
    for change in choices(a.params):
        for epochs in (1, 3):                           # by the third epoch everything that carries over has been used
            x, y = (forecast(m, change, epochs=epochs).result for m in (a, b))
            worst = max(float(np.abs(getattr(x, k) - getattr(y, k)).max()) for k in FIELDS)
            if worst > 1e-12:
                raise SystemExit("subnet %d: the reduced data gives other results (%g) with %s" % (a.netuid, worst, change))


def when(seconds: float) -> str:
    """The moment of a block as the page shows it, "23 December 2026, 12:31 UTC". Without strftime's names, which follow the locale."""
    t = time.gmtime(seconds)
    month = ("January February March April May June July August September October November December").split()[t.tm_mon - 1]
    return "%d %s %d, %02d:%02d UTC" % (t.tm_mday, month, t.tm_year, t.tm_hour, t.tm_min)


def page_file(m: Metagraph, rep: Report) -> Dict[str, Any]:
    """All that the page knows about one subnet."""
    d = pack(m)
    same_results(m, unpack(d))
    d.update(score=rep.score, flows=flows(m), findings=findings(rep, forecast(m).result.active_stake))
    return d


def write(ms: Iterable[Metagraph], seconds: float, out: str, only: Optional[List[int]] = None,
          left: Optional[List[List[Any]]] = None) -> Dict[str, Any]:
    """The page's files for these subnets, all of one block. ``seconds`` is the time of that block. Returns the index.
    ``left``: [netuid, why] for subnets that are left out; it may fill while ``ms`` is read."""
    index: List[List[Any]] = []
    found: Dict[str, int] = {}
    block = None
    os.makedirs(out, exist_ok=True)
    for m in ms:
        if block not in (None, m.block):
            raise SystemExit("need snapshots, all of one block")
        block, rep = m.block, lint(m)
        if only is None or m.netuid in only:
            with open(os.path.join(out, "%d.js" % m.netuid), "w", encoding="ascii") as fh:
                fh.write("subnetlintData(%s);\n" % dump(page_file(m, rep)))
        voters = int(np.any([x.weights.any(axis=1) for x in m.mechanisms or [m]], axis=0).sum())
        index.append([m.netuid, m.name, rep.score, m.n, voters])
        for kind in sorted({"%s %s" % (f.code, f.severity) for f in rep.findings} or {NOTHING + " info"}):
            found[kind] = found.get(kind, 0) + 1
    whole: Dict[str, Any] = {"block": block, "time": int(seconds), "when": when(seconds), "found": found, "subnets": index}
    if left:
        whole["out"] = left
    with open(os.path.join(out, "index.js"), "w", encoding="ascii") as fh:
        fh.write("subnetlintIndex(%s);\n" % dump(whole))
    return whole


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("snapshots", help="directory with one snapshot per subnet, all at the same block")
    ap.add_argument("--time", type=int, required=True, help="when that block was made, in seconds since 1970 (the chain's Timestamp.Now)")
    ap.add_argument("--only", help="write the files of these subnets only, separated by commas; the index still counts all of them")
    ap.add_argument("-o", "--out", default=OUT)
    a = ap.parse_args(argv)
    files = {int(re.sub(r"\D", "", os.path.basename(f))): f for f in glob.glob(os.path.join(a.snapshots, "*.json.gz"))}
    if not files:
        raise SystemExit("no snapshots in %s" % a.snapshots)
    write((load_snapshot(files[n]) for n in sorted(files)), a.time, a.out, [int(x) for x in a.only.split(",")] if a.only else None)
    print("%d subnets read" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
