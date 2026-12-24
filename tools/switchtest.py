#!/usr/bin/env python3
"""Test ``forecast --set`` on a real change of settings: the forecast from the block before it, beside what the chain recorded.

    python tools/switchtest.py read 27 9540498 yuma3=on --payouts 1,2,5,10,20,50,100,150 >> switches.csv
    python tools/switchtest.py split 72 9520500 --payouts 1,2,5,20 >> miners-share.csv
    python tools/switchtest.py page docs/data/switches-2026-12-24.csv      # draws the chart of docs/try/index.html

``read`` needs an archive node and patience, because public ones ration old blocks. It takes the subnet one block before the
change, and the dividends stored right after the first, second, ... payout that follows. One row per validator that had 1% of the
dividends or more before the change. "unchanged" is the same calculation without the change.

``split`` does it for a change of the miners' share of the emission, against the chain's own payout event, which lists the alpha for every
uid. One row per payout, in alpha a day. "misplaced" is half the sum of all differences between the two lists, over the larger of the two
totals: alpha that went to another uid than calculated counts once, alpha paid too much or too little in all counts half. "same_scores" is
the guess that everybody's incentive stays what it was at the last payout.
"""
from __future__ import annotations

import csv
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List

import numpy as np

from subnetlint.chain import MECHANISM_STRIDE, RAO, Client, RpcError, dec_int, dec_vec, fetch_metagraph, netuid_key, twox128, u16
from subnetlint.forecast import forecast, parse_setting
from subnetlint.model import Metagraph
from subnetlint.sim.epoch import U16, next_epoch_block

COLUMNS = ["netuid", "setting", "change_block", "payout", "block", "uid", "before", "forecast", "unchanged", "chain"]
SPLIT = ["netuid", "change_block", "payout", "block", "share_before", "share_after", "forecast", "unchanged", "chain", "misplaced", "misplaced_unchanged",
         "misplaced_same_scores", "validators_forecast", "validators_set", "owner_forecast", "owner_set", "note"]
OLD_RULE = 9334380           # before this block (21 October 2026, runtime 482) miners were paid the mean of their part and the validators'
EVENTS = twox128("System") + twox128("Events")
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "docs", "try", "index.html")
CASE = {"netuid": 27, "uid": 112, "last": 40}           # what the page shows: the subnet's largest validator, payouts 1 to 40


def patient(read: Callable[[], Any]) -> Any:
    for _ in range(40):
        try:
            return read()
        except RpcError as ex:
            print("waiting: %s" % str(ex)[:90], file=sys.stderr)
            time.sleep(45)
    raise SystemExit("the node does not answer")


def read(netuid: int, block: int, setting: str, payouts: List[int], out: Any = sys.stdout) -> None:
    c = Client("archive")
    m = patient(lambda: fetch_metagraph(netuid, client=c, block=block - 1))
    first, big = next_epoch_block(m), [int(u) for u in np.argsort(-m.dividends) if m.dividends[u] >= 0.01]
    w = csv.writer(out, lineterminator="\n")
    for k in payouts:
        at = first + (k - 1) * m.params.tempo
        raw = patient(lambda: c.query([netuid_key(x, netuid) for x in ("Dividends", "LastEpochBlock")], c.hash_of(at)))
        if dec_int(raw[1], 8) != at:
            raise SystemExit("no payout at block %d: the rhythm changed" % at)
        chain, fc = dec_vec(raw[0], 2) / U16, forecast(m, [parse_setting(setting)], epochs=k)
        for u in big:
            w.writerow([netuid, setting, block, k, at, u] + ["%.6f" % x for x in (m.dividends[u], fc.new.dividends[u], fc.base.dividends[u], chain[u])])


def paid(events: bytes, ids: List[int], n: int) -> np.ndarray:
    """Alpha per uid from ``IncentiveAlphaEmittedToMiners {netuid, emissions}`` of one payout, summed over the subnet's mechanisms.

    Not decoded by the metadata but found: the pallet's number (7), any event number, the netuid, and a list of exactly ``n`` amounts.
    """
    size, total = bytes([n << 2]) if n < 64 else u16(n << 2 | 1), np.zeros(n)
    for i in ids:
        key, found, p = u16(i) + size, [], 1
        while True:
            p = events.find(key, p + 1)
            if p < 0:
                break
            if events[p - 2] == 7 and len(events) >= p + len(key) + 8 * n:
                x = np.frombuffer(events, "<u8", n, p + len(key)) / RAO
                if x.sum() < 5000:                       # bytes that match by accident give absurd amounts
                    found.append(x)
        if len(found) != 1:
            raise SystemExit("%d payout events for %d in this block" % (len(found), i))
        total += found[0]
    return total


def misplaced(a: np.ndarray, b: np.ndarray) -> float:
    k = max(len(a), len(b))
    a, b = (np.pad(x, (0, k - len(x))) for x in (a, b))
    top = max(a.sum(), b.sum())
    return float(np.abs(a - b).sum() / 2 / top) if top > 0 else 0.0


def split_row(m: Metagraph, change: int, new: List[float], payout: int, block: int, blocks: int, alpha: np.ndarray) -> List[Any]:
    """``m``: the subnet one block before the change. ``alpha``: what the payout at ``block`` gave each uid for ``blocks`` blocks."""
    old, part = m.emission_split[4], new[4]
    f = forecast(m, [("miners_share", part)], epochs=payout)
    if payout == 1:                                      # the alpha gathered before the change still follows the old split
        before = change - m.last_epoch
        part = (old * before + part * (block - change)) / (block - m.last_epoch)
    told, same, scores = (np.floor(x * m.alpha_per_block * blocks * RAO + 1e-3) / RAO * 7200 / blocks          # the chain pays whole rao
                          for x in (f.new.incentive * part, f.base.incentive * old, m.earned() * part))
    chain = alpha * 7200 / blocks
    s = f.after.emission_split
    return [m.netuid, change, payout, block] + ["%.6g" % x for x in (
        old, new[4], told.sum(), same.sum(), chain.sum(), misplaced(told, chain), misplaced(same, chain), misplaced(scores, chain),
        s[3], new[3], s[2], new[2])] + ["paid by the older rule" if block < OLD_RULE else ""]


def split(netuid: int, block: int, payouts: List[int], out: Any = sys.stdout) -> None:
    c = Client("archive")
    m = patient(lambda: fetch_metagraph(netuid, client=c, block=block - 1))
    now = patient(lambda: c.query([netuid_key("SubnetEmissionWeights", netuid)], c.hash_of(block)))[0]
    new, first, w = (dec_vec(now, 8) / 2.0 ** 64).tolist(), next_epoch_block(m), csv.writer(out, lineterminator="\n")
    ids = [netuid + k * MECHANISM_STRIDE for k in range(max(1, len(m.mechanisms)))]

    def state(at: int, *items: str) -> List[Any]:
        return patient(lambda: c.query([netuid_key(x, netuid) for x in items] + [EVENTS], c.hash_of(at)))
    for k in payouts:
        at = dec_int(state(first + (k - 1) * m.params.tempo + m.params.tempo // 2, "LastEpochBlock")[0], 8)      # it may have been a few blocks late
        n, split_then, events = state(at, "SubnetworkN", "SubnetEmissionWeights")
        if split_then != now:
            raise SystemExit("the split has changed again before payout %d" % k)
        before = dec_int(state(at - 1, "LastEpochBlock")[0], 8)
        w.writerow(split_row(m, block, new, k, at, at - before, paid(events, ids, dec_int(n, 2))))


def rows(path: str) -> List[Dict[str, Any]]:
    with open(path, newline="") as fh:
        return [{k: v if k in ("setting", "note") else None if v == "" else float(v) if "." in v else int(v) for k, v in r.items()} for r in csv.DictReader(fh)]


def chart(data: List[Dict[str, Any]]) -> str:
    """The case of the page: a line for the forecast, a dot for every payout the chain recorded, and a table."""
    d = sorted((r for r in data if r["netuid"] == CASE["netuid"] and r["uid"] == CASE["uid"] and r["payout"] <= CASE["last"]), key=lambda r: r["payout"])
    left, right, top, bottom, low, high = 52, 628, 14, 214, 0.4, 0.8

    def x(k: float) -> float:
        return left + (right - left) * k / CASE["last"]

    def y(v: float) -> float:
        return bottom - (bottom - top) * (v - low) / (high - low)
    s = ['<svg viewBox="0 0 640 250" role="img" aria-label="Share of the validators\' pay that validator %d got after the switch, as forecast and '
         'as recorded. The table below has the numbers.">' % CASE["uid"]]
    for v in (0.4, 0.5, 0.6, 0.7, 0.8):
        s.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/><text x="%d" y="%.1f" text-anchor="end">%d%%</text>' % (left, right, y(v), y(v), left - 8, y(v) + 4, round(100 * v)))
    for k in (0, 10, 20, 30, 40):
        s.append('<text x="%.1f" y="%d" text-anchor="%s">%s</text>' % (
            x(k), bottom + 24, "end" if k == 40 else "middle", "switch" if k == 0 else "%d h" % (k * 72 / 60)))
    s.append('<line class="was" x1="%.1f" x2="%d" y1="%.1f" y2="%.1f"/>' % (x(0), right, y(d[0]["before"]), y(d[0]["before"])))
    s.append('<polyline class="told" points="%s"/>' % " ".join("%.1f,%.1f" % (x(r["payout"]), y(r["forecast"])) for r in d))
    s += ['<circle cx="%.1f" cy="%.1f" r="4.5"><title>Payout %d: forecast %.2f%%, chain %.2f%%</title></circle>' % (
        x(r["payout"]), y(r["chain"]), r["payout"], 100 * r["forecast"], 100 * r["chain"]) for r in d]
    s.append("</svg>")
    show = [r for r in d if r["payout"] in (1, 5, 10, 20)]
    t = ["<table><tr><th>Payout</th>%s</tr>" % "".join("<th>%d</th>" % r["payout"] for r in show)]
    for name, key in (("Forecast", "forecast"), ("Chain", "chain")):
        t.append("<tr><th>%s</th>%s</tr>" % (name, "".join("<td>%.2f%%</td>" % (100 * r[key]) for r in show)))
    return "\n".join(s + t + ["</table>"])


def page(path: str) -> None:
    with open(PAGE, encoding="utf-8") as fh:
        html = fh.read()
    new, n = re.subn(r"(<!-- chart -->\n).*?(\n<!-- /chart -->)", lambda f: f[1] + chart(rows(path)) + f[2], html, flags=re.S)
    if n != 1:
        raise SystemExit("no place for the chart in %s" % PAGE)
    with open(PAGE, "w", encoding="utf-8") as fh:
        fh.write(new)


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == "page":
        page(a[1])
    elif len(a) == 6 and a[0] == "read" and a[4] == "--payouts":
        read(int(a[1]), int(a[2]), a[3], [int(k) for k in a[5].split(",")])
    elif len(a) == 5 and a[0] == "split" and a[3] == "--payouts":
        split(int(a[1]), int(a[2]), [int(k) for k in a[4].split(",")])
    else:
        sys.exit(__doc__)
