#!/usr/bin/env python3
"""The forecast ledger: forecasts written down for every subnet before anybody changes a setting, and what came of them.

    python tools/ledger.py score LEDGER                    # look for changes since the last time, and compare them with the chain
    python tools/ledger.py page LEDGER site/ledger/index.html
    python tools/ledger.py check LEDGER                    # no forecast was changed after it was committed

LEDGER is a checkout, with its history, of the branch "ledger" of this repository:

  forecasts/BLOCK.json   made by tools/refresh.py from the state at that block, once a day, and never changed afterwards
  rows.json              one row for every change an owner made since, with the misses
  README.md              the rules, written before the first row

A forecast counts for a change only if GitHub had its commit before the block of the change was made. The rules of the comparison are in
RIGHT and in the README of the branch.
"""
from __future__ import annotations

import html
import json
import os
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import switchtest  # noqa: E402

from subnetlint.chain import (CONSENSUS_MODES, DEFAULTS, MECHANISM_STRIDE, Client, RpcError, dec_int, dec_param, dec_vec, netuid_key,  # noqa: E402
                              prefix, twox128, u16)
from subnetlint.forecast import check_settings  # noqa: E402
from subnetlint.model import Metagraph  # noqa: E402
from subnetlint.sim.epoch import U16, step  # noqa: E402

PAYOUTS = (1, 2, 20)
UNIT = 1e6                                  # shares are written as whole millionths
RIGHT = {"total": 0.01, "misplaced": 0.05, "validators": 0.01}
LARGE = 0.01                                # a validator with this part of the dividends is compared
LEAST = 0.0005                              # a smaller change of the miners' share is not one
# What is watched: the chain's number for the owner's call, and the storage item with the value.
CALLS = {"miners_share": (0x27, "SubnetEmissionWeights"), "yuma3": (0x15, "Yuma3On"), "liquid_alpha": (0x16, "LiquidAlphaOn"),
         "consensus_mode": (0x19, "SubnetEpochConsensus")}
URL = "https://github.com/lnvresearch/subnetlint/blob/ledger/"


class NotNow(Exception):
    """This cannot be compared yet, or not any more today. The rest goes on."""


# ---- the forecasts --------------------------------------------------------------------------------------------------------

def pack(x: np.ndarray) -> List[List[int]]:
    v = np.rint(np.asarray(x) * UNIT).astype(int)
    u = np.flatnonzero(v)
    return [u.tolist(), v[u].tolist()]


def unpack(x: List[List[int]], n: int = 0) -> np.ndarray:
    a = np.zeros(max([n] + [u + 1 for u in x[0]]))
    a[x[0]] = np.asarray(x[1], dtype=float) / UNIT
    return a


def ahead(m: Metagraph, settings: List[Tuple[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Shares of the 1st, 2nd and 20th payout if these settings came into force now. A number stands for "the same as at that payout"."""
    m, _ = check_settings(m, settings)
    out: Dict[str, Dict[str, Any]] = {"miners": {}, "validators": {}}
    for k in range(1, max(PAYOUTS) + 1):
        m, r = step(m)
        if k in PAYOUTS:
            for who, x in (("miners", r.incentive), ("validators", r.dividends)):
                now = pack(x)
                out[who][str(k)] = next((int(j) for j, y in out[who].items() if y == now), now)
    return out


def standing(m: Metagraph) -> Dict[str, Any]:
    """What is forecast for one subnet, whatever its owner does next: nothing, another miners' share, or one of the switches."""
    p = m.params
    d: Dict[str, Any] = {"name": m.name, "n": m.n, "tempo": p.tempo, "alpha_per_block": m.alpha_per_block, "emission_split": m.emission_split,
                         "set": {"yuma3": p.yuma3, "liquid_alpha": p.liquid_alpha, "consensus_mode": p.consensus_mode},
                         "last": {"miners": pack(m.earned()), "validators": pack(m.dividends)}, "as_it_is": ahead(m, [])}
    other = {"yuma3": not p.yuma3, "liquid_alpha": not p.liquid_alpha, "consensus_mode": "null" if p.consensus_mode == "yuma" else "yuma"}
    d["if"] = {}
    for name, value in other.items():
        x = ahead(m, [(name, value)])
        d["if"][name] = dict({"to": value}, **{who: y for who, y in x.items() if y != d["as_it_is"][who]})      # what is left out is as it is
    return d


def write(path: str, block: int, stamp: float, subnets: Dict[int, Dict[str, Any]]) -> None:
    """One line for each subnet, so that people can read it and git can compare it."""
    if os.path.exists(path):
        raise SystemExit("%s exists already, and forecasts are never changed" % path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = ["%s:%s" % (json.dumps(str(n)), json.dumps(subnets[n], separators=(",", ":"))) for n in sorted(subnets)]
    with open(path, "x", encoding="ascii") as fh:
        fh.write('{"block":%d,"time":%d,"payouts":%s,"unit":"millionths","subnets":{\n%s\n}}\n' % (block, stamp, json.dumps(PAYOUTS), ",\n".join(lines)))


def told(d: Dict[str, Any], what: str, value: Any, who: str, k: int) -> List[List[int]]:
    """The committed shares for payout ``k`` once ``what`` has this value."""
    x = d["as_it_is"][who]
    if what != "miners_share" and d["set"][what] != value:
        x = d["if"][what].get(who, x)
    y = x[str(k)]
    return x[str(y)] if isinstance(y, int) else y


# ---- the checkout of the branch -------------------------------------------------------------------------------------------

def git(where: str, *args: str) -> str:
    return subprocess.run(["git", "-C", where, *args], stdout=subprocess.PIPE, universal_newlines=True, check=True, timeout=120).stdout


def committed(where: str) -> Dict[int, int]:
    """Block -> when its forecasts were committed. Stops if a file was touched after that."""
    out: Dict[int, int] = {}
    for line in git(where, "log", "--no-renames", "--format=@%ct", "--name-status", "--", "forecasts").splitlines():
        if line.startswith("@"):
            stamp = int(line[1:])
        elif line:
            kind, name = line.split("\t")
            block = int(os.path.basename(name)[:-5])
            if kind != "A" or block in out:
                raise SystemExit("%s was changed after it was committed" % name)
            out[block] = stamp
    if git(where, "diff", "HEAD", "--name-only", "--", "forecasts"):
        raise SystemExit("a committed forecast is changed in this checkout")
    return out


def load(where: str) -> Dict[str, Any]:
    with open(os.path.join(where, "rows.json"), encoding="ascii") as fh:
        return json.load(fh)


def save(where: str, book: Dict[str, Any]) -> None:
    rows = ",\n".join(json.dumps(r, separators=(",", ":")) for r in sorted(book["rows"], key=lambda r: (r["block"], r["netuid"], r["what"])))
    with open(os.path.join(where, "rows.json"), "w", encoding="ascii") as fh:
        fh.write('{"looked_at":%d,"rows":[\n%s\n]}\n' % (book["looked_at"], rows) if rows else '{"looked_at":%d,"rows":[]}\n' % book["looked_at"])


# ---- what the owners did --------------------------------------------------------------------------------------------------

def call_key(netuid: int, number: int) -> bytes:
    return prefix("LastRateLimitedBlock") + b"\1" + u16(netuid) + bytes([number])


def value(what: str, raw: Optional[bytes]) -> Any:
    if what == "miners_share":
        return [round(float(x) / 2.0 ** 64, 9) for x in dec_vec(raw or bytes.fromhex(DEFAULTS["SubnetEmissionWeights"]), 8)]
    x = dec_param(CALLS[what][1], raw, 1)
    return CONSENSUS_MODES.get(x, "unknown") if what == "consensus_mode" else bool(x)


def changes(c: Client, ids: List[int], since: int, top: int, at: str) -> List[Dict[str, Any]]:
    """Every change of a watched setting after block ``since``, also those that were undone. The chain keeps the block of the last call of
    each kind, and the state before that block has the call before it."""
    keys = [(n, what) for n in ids for what in CALLS]
    last = [dec_int(x, 8) for x in c.query([call_key(n, CALLS[what][0]) for n, what in keys], at)]
    out = []
    for (n, what), block in zip(keys, last):
        while since < block <= top:
            now, before = c.hash_of(block), c.hash_of(block - 1)
            item = netuid_key(CALLS[what][1], n)
            new, stamp = c.query([item, twox128("Timestamp") + twox128("Now")], now)
            old, earlier, epoch, tempo, due, name = c.query([item, call_key(n, CALLS[what][0])] + [
                netuid_key(x, n) for x in ("LastEpochBlock", "Tempo", "PendingEpochAt", "SubnetIdentitiesV3")], before)
            a, b = value(what, old), value(what, new)
            if (abs(a[4] - b[4]) >= LEAST if what == "miners_share" else a != b):
                epoch, tempo, due = dec_int(epoch, 8), dec_param("Tempo", tempo, 2), dec_int(due, 8)
                out.append({"netuid": n, "what": what, "block": block, "time": dec_int(stamp, 8) // 1000, "before": a, "after": b, "last_epoch": epoch,
                            "tempo": tempo, "first": max(block, min(epoch + tempo, due) if due else epoch + tempo), "payouts": {}})
            block = dec_int(earlier, 8) if dec_int(earlier, 8) < block else 0
    return sorted(out, key=lambda r: (r["block"], r["netuid"]))


# ---- the comparison -------------------------------------------------------------------------------------------------------

def payout(c: Client, r: Dict[str, Any], k: int, top: int) -> Tuple[int, int, Dict[str, bytes]]:
    """(block of the k-th payout after the change, blocks it pays for, what is stored right after it)."""
    look = r["first"] + (k - 1) * r["tempo"] + r["tempo"] // 2          # a payout may be a few blocks late
    if look > top:
        raise NotNow("payout %d has not come yet" % k)
    n = r["netuid"]
    at = dec_int(c.query([netuid_key("LastEpochBlock", n)], c.hash_of(look))[0], 8)
    items = ("SubnetworkN", "Dividends", "Tempo", "MechanismCountCurrent", CALLS[r["what"]][1])
    got = c.query([netuid_key(x, n) for x in items] + [switchtest.EVENTS], c.hash_of(at))
    before = dec_int(c.query([netuid_key("LastEpochBlock", n)], c.hash_of(at - 1))[0], 8)
    return at, at - before, dict(zip(items + ("events",), got))


def compare(r: Dict[str, Any], d: Dict[str, Any], k: int, at: int, blocks: int, raw: Dict[str, bytes]) -> Dict[str, Any]:
    """One payout beside the committed forecast ``d``. Pure arithmetic: nothing here reads the chain or knows the date."""
    n, out = dec_int(raw["SubnetworkN"], 2), {"block": at}
    if r["what"] != "miners_share":
        chain = dec_vec(raw["Dividends"], 2) / U16
        guess, same = (unpack(x, n) for x in (told(d, r["what"], r["after"], "validators", k), told(d, r["what"], d["set"][r["what"]], "validators", k)))
        last = unpack(d["last"]["validators"], n)
        size = max(map(len, (chain, guess, same, last)))
        chain, guess, same, last = (np.pad(x, (0, size - len(x))) for x in (chain, guess, same, last))
        big = np.flatnonzero((last >= LARGE) | (chain >= LARGE))
        if not len(big):
            return dict(out, note="no validator had %d%% of the pay" % round(100 * LARGE))
        top = int(big[np.argmax(last[big])])
        off, off_same = (float(np.abs(x - chain)[big].max()) for x in (guess, same))
        return dict(out, uid=top, was=round(float(last[top]), 6), forecast=round(float(guess[top]), 6), chain=round(float(chain[top]), 6), validators=len(big),
                    off=round(off, 6), off_if_nothing_changed=round(off_same, 6), right=off <= RIGHT["validators"])
    ids = [r["netuid"] + j * MECHANISM_STRIDE for j in range(max(1, dec_param("MechanismCountCurrent", raw["MechanismCountCurrent"], 1)))]
    chain = switchtest.paid(raw["events"], ids, n) * 7200 / blocks
    old, part = r["before"][4], r["after"][4]
    if k == 1:                                           # what had gathered before the change still follows the old share
        part = (old * (r["block"] - r["last_epoch"]) + part * (at - r["block"])) / (at - r["last_epoch"])
    day = d["alpha_per_block"] * 7200
    guess, last = (unpack(x, n) for x in (told(d, "miners_share", None, "miners", k), d["last"]["miners"]))
    total, paid = float(guess.sum()) * part * day, float(chain.sum())
    wrong, wrong_last = switchtest.misplaced(guess * part * day, chain), switchtest.misplaced(last * part * day, chain)
    close = lambda x: bool(abs(x - paid) <= RIGHT["total"] * max(x, paid))  # noqa: E731
    return dict(out, forecast=round(total, 3), chain=round(paid, 3), total_right=close(total), total_right_if_nothing_changed=close(float(guess.sum()) * old * day),
                misplaced=round(wrong, 6), misplaced_with_last_scores=round(wrong_last, 6), right=wrong <= RIGHT["misplaced"],
                right_with_last_scores=wrong_last <= RIGHT["misplaced"])


def match(r: Dict[str, Any], commits: Dict[int, int]) -> Optional[int]:
    """The newest forecast that was committed before the block of the change was made."""
    good = [b for b, stamp in commits.items() if b < r["block"] and stamp < r["time"]]
    return max(good) if good else None


def follow(c: Client, r: Dict[str, Any], d: Dict[str, Any], top: int) -> None:
    """Fill in the payouts that have come since the last time."""
    for k in PAYOUTS:
        if str(k) in r["payouts"] or r.get("ended"):
            continue
        at, blocks, raw = payout(c, r, k, top)
        now, tempo = value(r["what"], raw[CALLS[r["what"]][1]]), dec_param("Tempo", raw["Tempo"], 2)
        same = abs(now[4] - r["after"][4]) < 1e-9 if r["what"] == "miners_share" else now == r["after"]
        if not same or tempo != r["tempo"]:
            r["ended"] = "%s changed again before payout %d" % ("the length of an epoch was" if same else "the setting was", k)
            return
        try:
            r["payouts"][str(k)] = compare(r, d, k, at, blocks, raw)
        except SystemExit as ex:                         # the payout event is not where it should be
            r["payouts"][str(k)] = {"block": at, "note": "could not be compared: %s" % ex}


def score(where: str, c: Client) -> Dict[str, Any]:
    """Everything a run adds. What the node does not give today stays open and is asked for tomorrow."""
    import refresh                                       # which imports this file for the forecasts
    trouble = (refresh.Stop, RpcError, OSError, ValueError, LookupError)
    commits, book = committed(where), load(where)
    if not commits:
        print("no forecast is committed yet")
        return book

    def forecasts(block: int) -> Dict[str, Any]:
        with open(os.path.join(where, "forecasts", "%d.json" % block), encoding="ascii") as fh:
            return json.load(fh)["subnets"]
    since = max(book["looked_at"], min(commits))
    try:
        at, top = c.head()
    except trouble as ex:
        print("the node is not there today: %s" % ex)
        return book
    try:
        ids = [n for n in c.list_netuids(at) if n]
        found = changes(c, ids, since, top, at)
    except trouble as ex:
        print("changes not looked for today: %s" % ex)
        found = []
    else:
        for r in found:
            block = match(r, commits)
            if block is None:
                continue                                 # nothing was committed before it: not a row, whatever came of it
            d = forecasts(block).get(str(r["netuid"]))
            r.update(name=d["name"] if d else "", forecast=block, committed=commits[block])
            if d is None:
                r["ended"] = "there was no forecast for this subnet that day"
            book["rows"].append(r)
        book["looked_at"] = top
    for r in book["rows"]:
        if r.get("ended") or len(r["payouts"]) == len(PAYOUTS):
            continue
        try:
            follow(c, r, forecasts(r["forecast"])[str(r["netuid"])], top)
        except NotNow:
            pass
        except trouble as ex:
            print("subnet %d at block %d stays open: %s" % (r["netuid"], r["block"], ex))
    print("%d new changes, %d rows" % (len(found), len(book["rows"])))
    return book


# ---- the page -------------------------------------------------------------------------------------------------------------

WHAT = {"miners_share": "Miners' share", "yuma3": "Yuma3", "liquid_alpha": "Liquid alpha", "consensus_mode": "Consensus"}


def pct(x: float, digits: int = 1) -> str:
    return "%.*f%%" % (digits, 100 * x)


def shown(what: str, x: Any) -> str:
    return pct(x[4]).replace(".0%", "%") if what == "miners_share" else x.capitalize() if isinstance(x, str) else "on" if x else "off"


def cells(r: Dict[str, Any], k: int) -> str:
    p = r["payouts"].get(str(k))
    if p is None or "note" in p:
        why = p["note"] if p else r.get("ended") or "not there yet"
        return '<td class="open">%s</td>' % html.escape(why[:1].upper() + why[1:])
    if r["what"] == "miners_share" and p["chain"] and not p["forecast"]:
        # Half of nothing and something is 50%, which would look better than a guess that names the wrong miners.
        x = "no pay for anybody was forecast<small>simple guess: %s went elsewhere</small><small>chain {:,.0f} alpha a day</small>".format(p["chain"]) % pct(p["misplaced_with_last_scores"])
    elif r["what"] == "miners_share":
        x = "%s went elsewhere<small>simple guess: %s</small><small>all miners: {:,.0f} alpha a day,<br>chain {:,.0f}</small>".format(p["forecast"], p["chain"]) % (
            pct(p["misplaced"]), pct(p["misplaced_with_last_scores"]))
    else:
        x = "off by %s<small>simple guess: %s</small><small>uid %d: %s, chain %s</small>" % (
            pct(p["off"], 2), pct(p["off_if_nothing_changed"], 2), p["uid"], pct(p["forecast"], 2), pct(p["chain"], 2))
    return '<td class="%s"><b>%s</b> %s</td>' % ("right" if p["right"] else "wrong", "Right:" if p["right"] else "Miss:", x)


def summary(rows: List[Dict[str, Any]]) -> str:
    out = []
    for name, some in (("Miners' share: who gets it", [r for r in rows if r["what"] == "miners_share"]), ("Switches: every large validator", [r for r in rows if r["what"] != "miners_share"])):
        line = []
        for k in PAYOUTS:
            p = [r["payouts"][str(k)] for r in some if "right" in r["payouts"].get(str(k), {})]
            guess = "right_with_last_scores" if name.startswith("Miners") else None
            plain = sum(x[guess] if guess else x["off_if_nothing_changed"] <= RIGHT["validators"] for x in p)
            line.append("<td>%s</td>" % ("<b>%d of %d</b><small>simple guess: %d</small>" % (sum(x["right"] for x in p), len(p), plain) if p else "none yet"))
        out.append("<tr><th>%s</th>%s</tr>" % (name, "".join(line)))
    return "<table><tr><th>Right at payout</th>%s</tr>\n%s</table>" % ("".join("<th>%d</th>" % k for k in PAYOUTS), "\n".join(out))


def table(rows: List[Dict[str, Any]], looked_at: int = 0) -> str:
    if not rows:
        return "<p>%sThe first rows appear here within a day or two of a change.</p>" % (
            "No owner has changed one of these settings between the first forecast and block %d. " % looked_at if looked_at else "")
    head = "<tr><th>Subnet</th><th>Change</th><th>Forecast committed</th>%s</tr>" % "".join('<th>Payout %d</th>' % k for k in PAYOUTS)
    out = []
    for r in sorted(rows, key=lambda r: (-r["block"], r["netuid"])):
        out.append("<tr><th>%d<small>%s</small></th><td>%s: %s &rarr; %s<small>block %d, %s</small></td><td><a href=\"%s\">block %d</a><small>%s earlier</small></td>%s</tr>" % (
            r["netuid"], html.escape(r["name"]), WHAT[r["what"]], shown(r["what"], r["before"]), shown(r["what"], r["after"]), r["block"], day(r["time"]),
            URL + "forecasts/%d.json" % r["forecast"], r["forecast"], hours(r["time"] - r["committed"]), "".join(cells(r, k) for k in PAYOUTS)))
    return '<div class="wide"><table>%s\n%s</table></div>' % (head, "\n".join(out))


def day(stamp: float) -> str:
    t = time.gmtime(stamp)
    return "%d %s, %02d:%02d UTC" % (t.tm_mday, "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[t.tm_mon - 1], t.tm_hour, t.tm_min)


def hours(seconds: float) -> str:
    return "%d min" % (seconds // 60) if seconds < 5400 else "%.0f h" % (seconds / 3600)


def page(where: str, path: str, extra: Optional[str] = None) -> None:
    """Put the rows into the page. ``extra``: a forecast file that is committed together with it."""
    commits, book = committed(where), load(where)
    names = sorted(set(commits) | ({int(os.path.basename(extra)[:-5])} if extra else set()))
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    state = "<p>%s committed so far%s.</p>" % ("%d sets of forecasts" % len(names) if len(names) != 1 else "One set of forecasts",
                                             (', the newest <a' if len(names) > 1 else ', <a') + ' href="%s">from block %d</a>' % (URL + "forecasts/%d.json" % names[-1], names[-1]) if names else "")
    a, b = "<!-- rows -->", "<!-- /rows -->"
    if text.count(a) != 1 or text.count(b) != 1:
        raise SystemExit("no place for the rows in %s" % path)
    new = text[:text.index(a) + len(a)] + "\n" + state + "\n" + summary(book["rows"]) + "\n" + table(book["rows"], book["looked_at"]) + "\n" + text[text.index(b):]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new)


def main(argv: Optional[List[str]] = None, client: Optional[Callable[[], Client]] = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if len(a) == 2 and a[0] == "score":
        import refresh
        save(a[1], score(a[1], client() if client else refresh.Polite("archive", waits=12, minutes=20)))
    elif len(a) in (3, 4) and a[0] == "page":
        page(*a[1:])
    elif len(a) == 2 and a[0] == "check":
        print("%d forecasts, none changed after its commit" % len(committed(a[1])))
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
