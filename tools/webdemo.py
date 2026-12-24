#!/usr/bin/env python3
"""Write the data of the browser page docs/try/ from saved snapshots.

    subnetlint survey --block 9785384 --snapshots snaps/ && python tools/webdemo.py snaps/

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
from typing import Any, Dict, List, Optional, Tuple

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
USUAL = 0.41                      # the miners' part of the emission unless the owner changes it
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
        "pay": {"miners": round(m.alpha_per_day()[0], 6), "validators": round(m.alpha_per_day()[1], 6), "all": 7200 * (m.alpha_per_block or 0)}, "raters": m.raters().tolist(),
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
        mechanisms=mechs if len(mechs) > 1 else [], mechanism_split=d["split"], params=Params(**d["params"]), name=d["name"])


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
    p = 100 * x
    return "%.0f%%" % p if p >= 9.95 or p == 0 else "%.1f%%" % p if p >= 0.05 else "less than 0.1%"


def _days(blocks: int) -> str:
    minutes = blocks / 5
    return "%s days" % _n(minutes / 1440) if minutes >= 2880 else "%.0f hours" % (minutes / 60) if minutes >= 120 else "%.0f minutes" % minutes


def _many(k: int, one: str, more: Optional[str] = None) -> str:
    return "%s %s" % (_n(k), one if k == 1 else more or one + "s")


def plain(f: Finding, m: Metagraph, rep: Report) -> Tuple[str, str, str]:
    """(headline, the numbers behind it, what to change) for one finding."""
    d, met, code, miners = f.data, rep.metrics, f.code, m.miners()
    earned = m.earned()
    earning, pay = int((earned[miners] > 0).sum()), m.alpha_per_day()[0]
    aside = m.emission_split[4] if m.emission_split else USUAL
    paid = aside >= 0.0005
    where = " (in incentive mechanism %d)" % d["mechanism"] if "mechanism" in d else ""
    uid = f.uids[0] if f.uids else None

    if code == "SL106":
        burned = "%s of the new tokens %s burned or recycled before anybody is paid." % (_pct(d["burned"]), "are") if d["burned"] >= 0.005 else ""
        fix = ("Owner: if this is on purpose, say so where miners look; if not, set the miners' share back. "
               "Miners: ask before you pay to register.")
        if not paid:
            per_day = USUAL * (m.alpha_per_block or 0) * 7200
            hope = float(earned[miners].sum() / earned.sum()) if earned.sum() > 0 else 0.0
            if earning:
                return ("Miners here compete for nothing.",
                        "The owner has set the miners' share of new tokens to 0%% (usual: 41%%). %s still %s a score that looks like pay. "
                        "It is worth 0 alpha a day, instead of about %s with the usual share. %s"
                        % (_many(earning, "miner"), "holds" if earning == 1 else "hold", _n(per_day * hope), burned), fix)
            return "Nothing is set aside for miners.", ("The owner has set the miners' share of new tokens to 0%% (usual: 41%%), and no miner earns "
                                                      "anything. %s" % burned), fix
        head = "Miners get %s of the new tokens instead of the usual 41%%." % _pct(aside) if d["missing"] > 0.05 else \
            "%s of the new tokens never reach anybody." % _pct(d["burned"])
        return head, ("The miners' share is %s, about %s alpha a day for all of them together. %s" % (_pct(aside), _n(pay), burned)).strip(), fix
    if code == "SL104":
        own, kept = d["withheld"], d["share"] - d["withheld"]
        head = "%s of the miners' %s never reaches a miner." % (_pct(d["share"]), "pay" if paid else "score")
        nums = []
        if own > 0:
            nums.append("%s lands on the owner's own uid%s, and the chain burns or recycles it%s." % (
                _pct(own), "" if len(m.owner_uids or []) == 1 else "s", ": about %s alpha a day" % _n(own * pay) if own * pay >= 1 else ""))
        if kept >= 0.005:
            nums.append("%s goes to other validators." % _pct(kept))
        if not earning:
            nums.append("No miner earns anything.")
        return head, " ".join(nums), (
            "Burning can be a deliberate choice: then publish how long it will last. If it is not, check which validators vote for these uids.")
    if code == "SL105":
        return ("One validator alone decides what miners earn.",
                "This subnet runs Null consensus: only the votes of uid %d count, and nobody can correct them. It last voted %s (%s) ago."
                % (uid, _many(d["age_blocks"], "block"), _days(d["age_blocks"])),
                "Tell miners who sets the votes, or switch the subnet back to Yuma consensus, where several validators count.")
    if code == "SL201":
        if m.null_consensus:
            return ("Pay is decided by votes that are %s old." % _days(d["max_age_blocks"]),
                    "Uid %d is the only validator that counts, and its last vote is %s blocks old. Those votes still decide what miners earn."
                    % (uid, _n(d["max_age_blocks"])), "Restart that validator, or let another one decide.")
        k, long = len(f.uids), _days(d["max_age_blocks"])
        return ("%s with %s of the stake %s stopped voting%s." % ("One validator" if k == 1 else "%d validators" % k, _pct(d["stake_share"]),
                                                                  "has" if k == 1 else "have", where),
                "%s silent for %s. After %s without a vote a validator no longer counts and earns nothing." % (
                    "It has been" if k == 1 else "The longest has been", long, _days(m.params.activity_cutoff)),
                "Whoever runs %s should check that the validator is up and that sending weights does not fail." % ("it" if k == 1 else "them"))
    if code == "SL101":
        top, k = d["top1_share"], d["nakamoto"]
        fix = "Get stake delegated to more validators, or say openly that %s decide%s." % ("one party" if k == 1 else "a few parties", "s" if k == 1 else "")
        if k == 1:
            return ("One validator can decide everything alone.", "Uid %d holds %s of the validator stake. Above half, its votes alone set the "
                    "result as long as it votes; the others' votes are cut down to match." % (uid, _pct(top)), fix)
        return ("%s validators together can decide everything." % {2: "Two", 3: "Three"}.get(k, str(k)),
                "They hold more than half of the validator stake; the largest alone has %s." % _pct(top), fix)
    if code == "SL102":
        return ("One miner takes %s of what all miners get." % _pct(d["top1_share"]) if d["top1_share"] > 0.25 else "Only %s." % _many(earning, "miner earns anything", "miners earn anything"),
                "%s of %s miners %s a share above zero. The largest is uid %d.%s" % (_n(d["earners"]), _n(len(miners)), "has" if d["earners"] == 1 else "have", uid,
                                                                                  "" if paid else " All of these shares pay nothing at the moment."),
                "Look at the scoring: curves where the winner takes all, or scores that all hit the maximum, lead to this. It can also be the design.")
    if code == "SL103":
        return ("One validator gets %s of the validators' pay." % _pct(d["top1_share"]), "It is uid %d, with %s of the validator stake.%s"
                % (uid, _pct(float(m.stake[uid] / m.stake[m.raters()].sum())), "" if d["top1_share"] < float(m.stake[uid] / m.stake[m.raters()].sum()) + 0.05 else
                   " When the pay is well above the stake, the others are usually cut down or have stopped voting."), "Check whether the other validators run the current version and vote every epoch.")
    if code == "SL202":
        k = len(f.uids)
        return ("%s slow to vote%s." % (_many(k, "validator is", "validators are"), where), "%s more than %s old, and an epoch takes %s. %s of the stake."
                % ("Its last vote is" if k == 1 else "Their last votes are", _days(3 * m.params.tempo), _days(m.params.tempo), _pct(d["stake_share"])), "Vote at least once per epoch.")
    if code == "SL203":
        k = len(f.uids)
        return ("%s without a vote%s." % (_many(k, "validator") if k != 1 else "One validator", where),
                "%s allowed to vote and %s stake (%s of the total), but no weights set." % ("It is" if k == 1 else "They are", "has" if k == 1 else "have",
                                                                                          _pct(d.get("stake_share", 1.0))),
                "Check that the validator runs and that sending weights does not fail unnoticed.")
    if code == "SL204":
        k = len(f.uids)
        return ("%s with most of the other validators." % _many(k, "validator disagrees", "validators disagree"),
                "Less than half of what uid %s vote%s for finds a majority, so the rest does not count and costs pay (trust %s)." % (
                    ", ".join(map(str, f.uids)), "s" if k == 1 else "", ", ".join("%.2f" % x for x in d["vtrust"])),
                "Compare the scoring code with the others': an old version or randomness in the scoring is the usual cause.")
    if code == "SL206":
        k, single, same = len(f.uids), "single target" in f.message, "uniform" in f.message
        does = "s" if k == 1 else ""
        what = "put%s all weight on a single uid" % does if single and not same else "give%s every miner the same weight" % does if same and not single else \
            "do%s not tell miners apart" % ("es" if k == 1 else "")
        return ("%s %s%s." % ("One validator" if k == 1 else "%d validators" % k, what, where),
                "%s %s of the validator stake. Such votes say little about who does good work." % ("It holds" if k == 1 else "Together they hold", _pct(d["stake_share"])),
                "Look at the scoring step. On a subnet where only the best miner is paid this is normal.")
    if code == "SL301":
        k, part = len(f.uids), d.get("identical_stake_share", d["stake_share"] if d["min_cosine"] >= 0.999 else 0.0)
        same = len(d.get("identical_uids", f.uids)) if part else 0
        head = "%d validators cast practically the same votes%s." % (same, where) if same else "%d validators vote very much alike%s." % (k, where)
        return (head, "Together they hold %s of the validator stake. This can be copying, one party with several validators, or one shared scoring service."
                % _pct(part or d["stake_share"]),
                "Find out who runs them. %s checks that differ per validator." % (
                    "Add" if m.params.commit_reveal else "Turn on commit-reveal, so that votes cannot be copied, and add"))
    if code == "SL401":
        return ("%s of the established miners earn nothing." % _pct(d["share"]), "%s of the %s past their protection period %s no share of the pay."
                % (_n(d["count"]), _many(int((m.age()[miners] >= m.params.immunity_period).sum()), "miner"), "has" if d["count"] == 1 else "have"),
                "Check whether the scoring leaves newcomers no chance, or whether the miner software does not work for them.")
    if code == "SL402":
        return ("Many places change hands: %s of all uids are new." % _pct(d["share"]), "They are still inside the protection period of %s blocks (%s)."
                % (_n(m.params.immunity_period), _days(m.params.immunity_period)), "Compare the protection period and the price of registering with how long scoring takes.")
    if code == "SL404":
        return ("Many miner places behind few addresses.", "%s %s miner places, with %s of the miners' share." % (
            _many(d["groups"], "network address serves", "network addresses serve"), _n(d["slots"]), _pct(d["incentive_share"])),
            "If the subnet counts on independent miners, limit places per address. Hosting many behind one address can be legitimate.")
    if code == "SL405":
        return ("%s without an address on record." % _many(earning, "earning miner"), "Validators cannot be calling %s directly." % (
            "it" if earning == 1 else "them"), "For information. Normal if miners hand in their work in another way.")
    if code == "SL501":
        return ("Votes can be read before they count.", "Commit-reveal is off%s." % (", and some validators already vote alike" if f.severity == "medium" else ""),
                "Owner: turn on commit-reveal, which hides votes until they can no longer be copied.")
    if code == "SL503":
        return ("Validators may not vote every epoch.", "They have to wait %s blocks between votes, and an epoch has %s." % (_n(m.params.weights_rate_limit), _n(m.params.tempo)),
                "Owner: lower the waiting time (weights_rate_limit) to one epoch.")
    if code == "SL504":
        return ("New miners can be thrown out before they are scored.", "They are protected for %s, and an epoch has %s." % (
            _many(m.params.immunity_period, "block"), _n(m.params.tempo)), "Owner: raise the protection period (immunity_period).")
    if code == "SL601":
        return ("%s far less than %s stake suggests." % (_many(len(f.uids), "validator earns", "validators earn"), "its" if len(f.uids) == 1 else "their"),
                "Uid %s: less than a quarter of the pay that goes with the stake." % ", ".join(map(str, f.uids)), "Compare its votes with those of the majority.")
    if code == "SL702":
        return ("The pay is split over %d separate contests." % len(d.get("split", [])), "Their shares: %s." % ", ".join(_pct(x) for x in d.get("split", [])),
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


def findings(rep: Report) -> List[Dict[str, str]]:
    null = rep.metagraph.null_consensus
    order = sorted(rep.findings, key=lambda f: (-sev_rank(f.severity), not (null and f.code == "SL201"), FIRST.index(f.code) if f.code in FIRST else len(FIRST), f.code))
    out = []
    for f in order:
        head, nums, fix = plain(f, rep.metagraph, rep)
        out.append({"code": f.code, "severity": f.severity, "head": head, "numbers": nums, "fix": fix})
    return out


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


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("snapshots", help="directory with one snapshot per subnet, all at the same block")
    ap.add_argument("--when", default="", help="the date of that block, as the page shows it")
    ap.add_argument("-o", "--out", default=OUT)
    a = ap.parse_args(argv)
    ms = sorted(map(load_snapshot, glob.glob(os.path.join(a.snapshots, "*.json.gz"))), key=lambda m: m.netuid)
    if not ms or len({m.block for m in ms}) != 1:
        raise SystemExit("need snapshots, all of one block")
    index = []
    for m in ms:
        rep, d = lint(m), pack(m)
        same_results(m, unpack(d))
        d.update(score=rep.score, flows=flows(m), findings=findings(rep))
        with open(os.path.join(a.out, "%d.js" % m.netuid), "w", encoding="ascii") as fh:
            fh.write("subnetlintData(%s);\n" % dump(d))
        index.append([m.netuid, m.name, rep.score, rep.count("high"), d["findings"][0]["head"] if d["findings"] else ""])
    with open(os.path.join(a.out, "index.js"), "w", encoding="ascii") as fh:
        fh.write("subnetlintIndex(%s);\n" % dump({"block": ms[0].block, "when": a.when, "subnets": index}))
    print("%d subnets written" % len(ms))
    return 0


if __name__ == "__main__":
    sys.exit(main())
