#!/usr/bin/env python3
"""Build the published site with today's data, or stop and build nothing.

    python tools/refresh.py site --previous published-index.js

Copies docs/ to ``site`` and replaces the data of the browser page (try/data/) by every subnet as it is at one block, read from a
public node. The directory appears only if every check passes, so whoever publishes it never has half a page. Nothing in the
repository changes, and the examples in try/fixed/ stay as they are.

What is checked, in this order:
  time      the block is newer than the published one, and its time, which comes from the chain, fits this computer's clock
  subnets   as many as the chain counts; one that has gone is asked for by name, and only a few may go or come at once
  sizes     uids, voting validators and bytes, for each subnet and in all, compared with the published data
  results   for a few subnets, another node is asked again through the command line, and has to give what the page calculates
The tests of the page (tests/test_web.py) are a further step, see .github/workflows/refresh.yml.

One request at a time with a pause after each, and a limit on how often and how long the node may keep us waiting in all: when it
is in trouble, this stops and leaves it alone until the next day.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import webdemo  # noqa: E402

from subnetlint.chain import Client, RpcError, dec_int, fetch_metagraph, netuid_key, prefix, twox128, u16  # noqa: E402
from subnetlint.model import Metagraph  # noqa: E402

ROOT = os.path.join(HERE, os.pardir)
CLOCK = 30 * 60             # seconds the newest finalized block and this computer's clock may be apart
GONE, NEW = 5, 12           # subnets that may disappear or appear between two refreshes; more needs a person to look
RANGE = (0.6, 1.6)          # totals against the published ones
BYTES = (300_000, 3_000_000)          # what the page's data may weigh
SAMPLE = 4                  # subnets that are read a second time
SAME = 1.5e-6               # the command line prints six decimals


class Stop(Exception):
    """This refresh is not published."""


class Polite(Client):
    """One request at a time, a pause after each, and a budget of trouble for the whole run."""

    def __init__(self, network: str, pause: float = 0.25, waits: int = 20, minutes: float = 40):
        super().__init__(network, timeout=30, retries=4, on_wait=self._waiting)
        self.network = "refresh"             # not "finney": then a block the node has dropped is an error, not a reason to ask another node
        self.pause, self.waits, self.end = pause, waits, time.monotonic() + 60 * minutes
        self.calls = 0

    def _waiting(self, why: str) -> None:
        self.waits -= 1
        print("waiting: %s" % why, file=sys.stderr, flush=True)
        if self.waits < 0:
            raise Stop("the node is in trouble: too many failed requests")

    def call(self, method: str, params: Optional[list] = None) -> Any:
        if time.monotonic() > self.end:
            raise Stop("the node is too slow: out of time")
        self.calls += 1
        try:
            return super().call(method, params)
        finally:
            time.sleep(self.pause)

    def query(self, keys, at, chunk=300, workers=1):
        return [v for i in range(0, len(keys), chunk) for v in super(Polite, self).query(keys[i:i + chunk], at, chunk)]


def number(c: Client, key: bytes, at: str) -> int:
    return dec_int(c.one(key, at), 8)


def check_time(block: int, stamp: float, now: float, before: Dict[str, Any]) -> None:
    if abs(now - stamp) > CLOCK:
        raise Stop("block %d says it was made at %s, and this computer's clock says %s: the node is behind, or one of the clocks is wrong" % (
            block, webdemo.when(stamp), webdemo.when(now)))
    if block <= before["block"] or stamp <= before.get("time", 0):
        raise Stop("block %d is not newer than the published block %d" % (block, before["block"]))


def subnets(c: Client, at: str, before: Dict[str, Any]) -> List[int]:
    """Every subnet at this block. The node's list has to agree with the chain's own count and with what was there before."""
    ids = c.list_netuids(at)
    counted = dec_int(c.one(prefix("TotalNetworks"), at), 2)
    if len(ids) != counted:
        raise Stop("the node lists %d subnets, the chain counts %d" % (len(ids), counted))
    ids, had = [n for n in ids if n], {s[0] for s in before["subnets"]}
    gone, new = sorted(had - set(ids)), sorted(set(ids) - had)
    for n in gone:
        if any(c.query([prefix("NetworksAdded") + u16(n), netuid_key("SubnetworkN", n)], at)):
            raise Stop("subnet %d is missing from the node's list, but the chain has it" % n)
    if len(gone) > GONE or len(new) > NEW:
        raise Stop("%d subnets gone (%s) and %d new (%s) since block %d: more than expected" % (
            len(gone), ", ".join(map(str, gone[:9])), len(new), ", ".join(map(str, new[:9])), before["block"]))
    print("%d subnets; gone since block %d: %s; new: %s" % (len(ids), before["block"], gone or "none", new or "none"))
    return ids


def check_one(m: Metagraph) -> None:
    """What holds for every subnet, however small. A value the node left out would show here."""
    if len(set(m.hotkeys)) != m.n:
        raise Stop("subnet %d: %d uids share %d hotkeys" % (m.netuid, m.n, len(set(m.hotkeys))))
    if not m.stake.sum() > 0 or m.last_epoch is None or not 0 <= m.block - m.last_epoch < 400_000:
        raise Stop("subnet %d: no stake, or no epoch for weeks" % m.netuid)
    if (m.registered_at > m.block).any() or not (m.registered_at > 0).any():
        raise Stop("subnet %d: impossible blocks of registration" % m.netuid)
    for name in ("incentive", "dividends"):
        for total in ([float(x.incentive.sum()) for x in m.mechanisms] if m.mechanisms and name == "incentive" else [float(getattr(m, name).sum())]):
            if total != 0 and abs(total - 1) > 0.02:
                raise Stop("subnet %d: the shares of %s add up to %.3f" % (m.netuid, name, total))
    if m.emission_split is None or not 0.3 < sum(m.emission_split) < 1 + 1e-9:
        raise Stop("subnet %d: the split of the emission makes no sense" % m.netuid)


def check_sizes(index: Dict[str, Any], before: Dict[str, Any], data: str) -> None:
    old = {s[0]: s for s in before["subnets"]}
    small = [s[0] for s in index["subnets"] if len(old.get(s[0], ())) > 4 and s[3] < 0.5 * old[s[0]][3]]
    if len(small) > GONE:
        raise Stop("subnets %s lost more than half of their uids" % ", ".join(map(str, small[:9])))
    for name, col in (("uids", 3), ("voting validators", 4)):
        if all(len(s) > 4 for s in before["subnets"]):
            now, was = (sum(s[col] for s in x["subnets"]) for x in (index, before))
            if not RANGE[0] * was <= now <= RANGE[1] * was:
                raise Stop("%d %s in all, and %d in the published data" % (now, name, was))
    mute = [s[0] for s in index["subnets"] if s[4] == 0 and len(old.get(s[0], ())) > 4 and old[s[0]][4] > 0]
    if len(mute) > GONE:
        raise Stop("subnets %s have lost all their votes" % ", ".join(map(str, mute[:9])))
    names = set(os.listdir(data))
    want = {"%d.js" % s[0] for s in index["subnets"]} | {"index.js"}
    if names != want:
        raise Stop("files and list differ: %s" % sorted(names ^ want)[:9])
    total = sum(os.path.getsize(os.path.join(data, x)) for x in names)
    if not BYTES[0] < total < BYTES[1]:
        raise Stop("the data have %d bytes" % total)


def sample(ms: Dict[int, Dict[str, bool]], block: int) -> List[int]:
    """Other subnets every day, and always one of each kind."""
    ids, day = sorted(ms), block // 7200
    out = [ids[(day * 7 + k * len(ids) // SAMPLE) % len(ids)] for k in range(SAMPLE)]
    for kind in ("null", "several"):
        some = [n for n in ids if ms[n][kind]]
        if some and not any(ms[n][kind] for n in out):
            out.append(some[day % len(some)])
    return sorted(set(out))


def command(*args: str) -> Dict[str, Any]:
    done = subprocess.run([sys.executable, "-m", "subnetlint", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=900)
    if done.returncode not in (0, 2):
        raise Stop("subnetlint %s: %s" % (" ".join(args[:3]), done.stderr.strip()[-300:]))
    return json.loads(done.stdout) if done.stdout.strip().startswith("{") else {}


def page(path: str, settings: List[Any], epochs: int) -> Dict[str, Any]:
    """What docs/try/yuma.js calculates from one of the new files."""
    job = json.dumps([{"file": os.path.abspath(path), "settings": dict(settings), "epochs": epochs}])
    done = subprocess.run(["node", os.path.join(ROOT, "tests", "web_run.js")], input=job, stdout=subprocess.PIPE, universal_newlines=True, check=True, timeout=300)
    return json.loads(done.stdout)


def check_results(ids: List[int], block: int, data: str, network: str, work: str) -> int:
    """Read these subnets again from ``network`` with the command line, and compare what it says with the page's data."""
    compared = 0
    for n in ids:
        d, snap = webdemo.read(os.path.join(data, "%d.js" % n)), os.path.join(work, "again-%d.json.gz" % n)
        command("snapshot", "--netuid", str(n), "--block", str(block), "--network", network, "-o", snap)
        scan = command("scan", "--snapshot", snap, "--format", "json")
        if (scan["score"], sorted((f["code"], f["severity"]) for f in scan["findings"])) != (d["score"], sorted((f["code"], f["severity"]) for f in d["findings"])):
            raise Stop("subnet %d: the command line finds something else than the page shows" % n)
        for change in webdemo.choices(webdemo.unpack(d).params):
            js = page(os.path.join(data, "%d.js" % n), list(change), 2)
            text = ["%s=%s" % (k, v if isinstance(v, str) else "on" if v else "off") for k, v in change]
            cli = command("forecast", "--snapshot", snap, "--epochs", "2", "--format", "json", *[x for t in text for x in ("--set", t)])
            for who, name in (("validators", "dividends"), ("validators", "validator_trust"), ("miners", "incentive")):
                for row in cli[who]:
                    compared += 1
                    if abs(row[name]["changed"] - js[name][row["uid"]]) > SAME:
                        raise Stop("subnet %d uid %d: %s is %.6f on the command line and %.6f on the page (%s)" % (
                            n, row["uid"], name, row[name]["changed"], js[name][row["uid"]], text or "as set"))
        print("subnet %d: read again from %s, same findings, same results" % (n, network))
    return compared


def refresh(site: str, before: Dict[str, Any], network: str, second: str, clock: Callable[[], float] = time.time, **polite: Any) -> Dict[str, Any]:
    if os.path.exists(site):
        raise Stop("%s exists already" % site)
    c = Polite(network, **polite)
    with tempfile.TemporaryDirectory() as work:
        at, block = c.head()
        stamp = number(c, twox128("Timestamp") + twox128("Now"), at) / 1000
        check_time(block, stamp, clock(), before)
        ids = subnets(c, at, before)
        kinds: Dict[int, Dict[str, bool]] = {}

        def read():
            for n in ids:
                m = fetch_metagraph(n, client=c, at=at)
                check_one(m)
                kinds[n] = {"null": m.null_consensus, "several": bool(m.mechanisms)}
                yield Metagraph.from_dict(json.loads(json.dumps(m.to_dict())))        # rounded as in a snapshot file, which is what others compare with

        new = os.path.join(work, "site")
        data = os.path.join(new, "try", "data")
        shutil.copytree(os.path.join(ROOT, "docs"), new)
        shutil.rmtree(data)
        index = webdemo.write(read(), stamp, data)
        print("%d subnets at block %d (%s), %d requests" % (len(index["subnets"]), block, index["when"], c.calls))
        check_sizes(index, before, data)
        print("%d numbers compared" % check_results(sample(kinds, block), block, data, second, work))
        shutil.move(new, site)
    return index


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("site", help="directory to create, with the site to publish")
    ap.add_argument("--previous", default=os.path.join(ROOT, "docs", "try", "data", "index.js"), metavar="FILE",
                    help="try/data/index.js of the page that is published now (default: the one in the repository)")
    ap.add_argument("--network", default="finney", help="node to read from")
    ap.add_argument("--second", default="archive", help="another node, to read a few subnets again")
    a = ap.parse_args(argv)
    try:
        refresh(a.site, webdemo.read(a.previous), a.network, a.second)
    except (Stop, SystemExit, RpcError, ValueError, KeyError, OSError, subprocess.SubprocessError) as ex:
        print("Not refreshed: %s. What is published stays." % str(ex).rstrip("."), file=sys.stderr)
        return 1
    print("ready to publish: %s" % a.site)
    return 0


if __name__ == "__main__":
    sys.exit(main())
