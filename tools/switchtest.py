#!/usr/bin/env python3
"""Test ``forecast --set`` on a real change of settings: the forecast from the block before it, beside what the chain recorded.

    python tools/switchtest.py read 27 9540498 yuma3=on --payouts 1,2,5,10,20,50,100,150 >> switches.csv
    python tools/switchtest.py page docs/data/switches-2026-12-24.csv      # draws the chart of docs/try/index.html

``read`` needs an archive node and patience, because public ones ration old blocks. It takes the subnet one block before the
change, and the dividends stored right after the first, second, ... payout that follows. One row per validator that had 1% of the
dividends or more before the change. "unchanged" is the same calculation without the change.
"""
from __future__ import annotations

import csv
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List

import numpy as np

from subnetlint.chain import Client, RpcError, dec_int, dec_vec, fetch_metagraph, netuid_key
from subnetlint.forecast import forecast, parse_setting
from subnetlint.sim.epoch import U16, next_epoch_block

COLUMNS = ["netuid", "setting", "change_block", "payout", "block", "uid", "before", "forecast", "unchanged", "chain"]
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


def rows(path: str) -> List[Dict[str, Any]]:
    with open(path, newline="") as fh:
        return [{k: v if k == "setting" else float(v) if "." in v else int(v) for k, v in r.items()} for r in csv.DictReader(fh)]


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
    else:
        sys.exit(__doc__)
