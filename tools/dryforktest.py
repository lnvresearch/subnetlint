#!/usr/bin/env python3
"""Calculate the what-if cases that Dryfork publishes, and compare uid by uid.

Dryfork (https://github.com/edycutjong/dryfork) is another entry of the same hackathon. It runs the chain's own released runtime on a copy of a
subnet, in an epoch that has already happened, with one thing changed. Its repository has the results as files, with the values the
runtime stored for every uid. That makes them a test for a model like ours: what the real code does with a change that nobody made.

    git clone --depth 1 https://github.com/edycutjong/dryfork /tmp/dryfork
    python tools/dryforktest.py /tmp/dryfork/evidence > docs/data/dryfork-2026-12-26.csv

Only the files evidence/what-if-*.json and evidence/yuma3-114.json are read; none of its code is run. The state one block before each epoch comes from a
public archive node. "steps" is the largest difference of any uid in the chain's smallest step, 1/65535; "unchanged" is the same for the epoch without the
change. With commit-reveal, hidden votes can be opened in the block of the epoch itself, before it is calculated. The state one block earlier does not have
them, so where that happened ("opened_votes": how many validators) the case is calculated once more with them. "seconds" is our calculation of the epoch with
the change, on this computer, without reading the state; "dryfork_seconds" is the time its report gives, on its author's, with reading.
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re
import sys
import time
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from subnetlint.chain import Client, fetch_metagraph
from subnetlint.forecast import forecast
from subnetlint.model import Metagraph
from subnetlint.sim.epoch import U16, run_epoch

COLUMNS = ["netuid", "epoch", "change", "uids", "moved", "incentive_steps", "dividends_steps", "unchanged_steps", "opened_votes", "steps_with_them", "seconds", "dryfork_seconds", "note"]


def changed(m: Metagraph, text: str) -> Optional[Tuple[Metagraph, List[Tuple[str, Any]]]]:
    """(the subnet, settings for ``forecast``) for a change as Dryfork writes it. None: it does not touch what an epoch stores."""
    kind, _, what = text.partition(" ")
    name, _, value = what.partition("=")
    if kind == "--silence":
        def quiet(x: Any) -> Any:
            W = x.weights.copy()
            W[int(what)] = 0
            lu = x.last_update.copy()
            lu[int(what)] = 0
            return replace(x, weights=W, last_update=lu)
        return replace(quiet(m), mechanisms=[quiet(x) for x in m.mechanisms]), []
    if name == "yuma3_enabled":
        return m, [("yuma3", value == "on")]
    if name == "epoch_consensus":
        return m, [("consensus_mode", value)]
    if name == "activity_cutoff_factor":
        return m, [("activity_cutoff", max(1, int(value) * m.params.tempo // 1000))]
    if name == "mechanism_split":
        return replace(m, mechanism_split=[int(x) / U16 for x in value.split(",")]), []
    if kind == "--split":
        return None
    raise SystemExit("unknown change: %s" % text)


def stored(x: np.ndarray) -> np.ndarray:
    return np.floor(x * U16 + 1e-6)


def opened(m: Metagraph, then: Metagraph) -> Tuple[Metagraph, int]:
    """The subnet with the votes as they are right after the epoch, and how many validators' votes that changes."""
    mechs = [replace(x, weights=y.weights) for x, y in zip(m.mechanisms, then.mechanisms)]
    pairs = [(x.weights, y.weights) for x, y in zip(m.mechanisms or [m], then.mechanisms or [then])]
    return replace(m, weights=then.weights, mechanisms=mechs), int(np.any([np.abs(a - b).sum(axis=1) > 1e-9 for a, b in pairs], axis=0).sum())


def compare(m: Metagraph, then: Metagraph, report: Dict[str, Any]) -> List[Any]:
    text = report["change"]["text"].strip()
    block, slots = report["epochBlock"], report["slots"]
    row = [m.netuid, block, text]
    to = changed(m, text)
    if to is None:
        return row + [len(slots), sum(s["moved"] for s in slots), "", "", "", "", "", "", report["timing"]["seconds"], "divides the pay after the epoch, not compared here"]
    start = time.perf_counter()
    r = forecast(to[0], to[1]).result
    seconds = time.perf_counter() - start
    base = run_epoch(m, block)

    def steps(res: Any, side: str) -> Tuple[int, int]:
        parts = res.mechanisms or [res]
        inc = [abs(stored(p.incentive)[s["uid"]] - x["values"]["incentive"][side]) for s in slots for p, x in zip(parts, s["mech"])]
        div = [abs(stored(res.dividends)[s["uid"]] - s["values"]["dividends"][side]) for s in slots]
        return int(max(inc)), int(max(div))
    a, b = steps(r, "after"), steps(base, "before")
    with_them, count = opened(m, then)
    again: Any = ""
    if count:
        x, settings = changed(with_them, text) or (m, [])
        again = max(steps(forecast(x, settings).result, "after") + steps(run_epoch(with_them, block), "before"))
    return row + [len(slots), sum(s["moved"] for s in slots), a[0], a[1], max(b), count, again, "%.4f" % seconds, report["timing"]["seconds"], ""]


def reports(where: str) -> List[Dict[str, Any]]:
    out = []
    for path in sorted(glob.glob(os.path.join(where, "what-if-*.json")), key=lambda p: int(re.sub(r"\D", "", os.path.basename(p)))):
        with open(path, encoding="utf-8") as fh:
            out += [x["report"] for x in json.load(fh)["runs"] if "report" in x]
    with open(os.path.join(where, "yuma3-114.json"), encoding="utf-8") as fh:
        return out + [json.load(fh)]


def main(where: str, out: Any = sys.stdout) -> None:
    c, ms = Client("archive"), {}
    w = csv.writer(out, lineterminator="\n")
    w.writerow(COLUMNS)
    for report in reports(where):
        key = report["netuid"], report["epochBlock"]
        if key not in ms:
            if c.hash_of(key[1]) != report["blockHash"]:
                raise SystemExit("block %d is not the one in the report" % key[1])
            ms[key] = [fetch_metagraph(key[0], client=c, block=b) for b in (key[1] - 1, key[1])]
        w.writerow(compare(*ms[key], report))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
