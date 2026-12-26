#!/usr/bin/env python3
"""Build the published site with today's data, or stop and build nothing.

    python tools/refresh.py site --previous published-index.js --forecasts ledger/forecasts

Copies docs/ to ``site`` and replaces the data of the browser page (try/data/) by every subnet as it is at one block, read from a
public node. The directory appears only if every check passes, so whoever publishes it never has half a page. Nothing in the
repository changes, and the examples in try/fixed/ stay as they are.

What is checked, in this order:
  time      the block is newer than the published one, and its time, which comes from the chain, fits this computer's clock
  subnets   as many as the chain counts; one that has gone is asked for by name, and only a few may go or come in a day
  values    what every subnet has set may not come as "not set", and nothing may be cut short
  sizes     uids, voting validators and bytes, for each subnet and in all, compared with the published data
  results   another node is asked for a few subnets, others every day, and for every one that looks odd: its answer has to give the same
            file of the page, and the command line has to say what the page says
With --forecasts it also writes that day's file for the forecast ledger (tools/ledger.py) from the same subnets, under the same condition.

The tests of the page (tests/test_web.py) are a further step, see .github/workflows/refresh.yml.

A subnet that looks odd is not refused, because owners do odd things; it is published if both nodes agree. One that cannot be calculated
(no uids yet, or rules this version does not know) is left out and named on the page, if both nodes agree and there are at most three.

Each node gets one request at a time with a pause after each, and there is a limit on how often and how long it may keep us waiting in
all: when it is in trouble, this stops and leaves it alone until the next day.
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
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger  # noqa: E402
import webdemo  # noqa: E402

from subnetlint.chain import Client, RpcError, UnknownSubnet, dec_int, fetch_metagraph, prefix, twox128, u16  # noqa: E402
from subnetlint.forecast import forecast  # noqa: E402
from subnetlint.lint import lint  # noqa: E402
from subnetlint.model import Metagraph, save_snapshot  # noqa: E402
from subnetlint.sim.epoch import CannotSimulate  # noqa: E402

ROOT = os.path.join(HERE, os.pardir)
CLOCK = 30 * 60             # seconds the newest finalized block and this computer's clock may be apart
GONE, NEW = 5, 12           # subnets that may disappear or appear in a day
RANGE = (0.6, 1.6)          # totals against the published ones, for each day between
BYTES = (300_000, 3_000_000)          # what the page's data may weigh
SAMPLE = 4                  # subnets that are read a second time
ODD, LEFT = 12, 3           # subnets that may look odd, and that may be left out
SAME = 1.5e-6               # the command line prints six decimals

# Every subnet on the chain has these (looked at on 24 December 2026), so "not set" is a hole in the answer, or a subnet of today.
ALWAYS = """Incentive Dividends Consensus ValidatorTrust Emission ValidatorPermit Active LastUpdate Tempo ImmunityPeriod MinAllowedWeights
    MaxAllowedUids Burn Kappa SubnetOwner SubnetOwnerHotkey LastEpochBlock PendingEpochAt SubnetEmissionWeights TaoWeight StakeThreshold Keys
    BlockAtRegistration OwnedHotkeys""".split()
# These are not set on some. The part of all subnets where not one may be set, well above what it was that day.
SOME = {"SubnetIdentitiesV3": 0.2, "SubnetAlphaOutEmission": 0.2, "MaxWeightsLimit": 0.4, "ActivityCutoffFactorMilli": 0.5, "Weights": 0.3, "Bonds": 0.3,
        "ParentKeys": 0.3, "TotalHotkeyAlpha": 0.1, "Yuma3On": 0.9, "CommitRevealWeightsEnabled": 0.7, "BondsPenalty": 0.8, "Axons": 0.6}
NAMES = {prefix(x): x for x in ALWAYS + list(SOME)}


class Stop(Exception):
    """This refresh is not published."""


class Polite(Client):
    """One request at a time, a pause after each, and a budget of trouble for the whole run."""

    def __init__(self, network: str, pause: float = 0.25, waits: int = 20, minutes: float = 40):
        super().__init__(network, timeout=30, retries=4, on_wait=self._waiting)
        self.network = "refresh"             # not "finney": then a block the node has dropped is an error, not a reason to ask another node
        self.pause, self.waits, self.end = pause, waits, time.monotonic() + 60 * minutes
        self.calls = 0
        self.asked: Counter = Counter()
        self.unset: Counter = Counter()
        self.bare: Counter = Counter()                   # on how many subnets nothing of this kind is set

    def _late(self) -> None:
        if time.monotonic() > self.end:
            raise Stop("the node is too slow: out of time")

    def _read(self, answer: Any) -> bytes:
        """In pieces, because a time limit per read does not end an answer that drips."""
        out = []
        while time.monotonic() <= self.end:
            left = getattr(answer, "length", None)
            out.append(answer.read1(1 << 16))
            if left is not None and answer.length == left:
                answer.length -= len(out[-1])            # older Pythons (3.9, 3.10) do not count what read1 gives, and wait for more
            if not out[-1]:
                return b"".join(out) + answer.read()     # nothing is left; this frees the connection for the next request
        raise OSError("out of time")                     # and then _waiting ends it

    def _waiting(self, why: str) -> None:
        self._late()
        self.waits -= 1
        print("waiting: %s" % why, file=sys.stderr, flush=True)
        if self.waits < 0:
            raise Stop("the node is in trouble: too many failed requests")

    def call(self, method: str, params: Optional[list] = None) -> Any:
        self._late()
        self.calls += 1
        try:
            return super().call(method, params)
        finally:
            time.sleep(self.pause)

    def query(self, keys, at, chunk=300, workers=1):
        out = [v for i in range(0, len(keys), chunk) for v in super(Polite, self).query(keys[i:i + chunk], at, chunk)]
        for k, v in zip(keys, out):
            name = NAMES.get(k[:32])
            self.asked[name] += 1
            self.unset[name] += v is None
        return out


def number(c: Client, key: bytes, at: str) -> int:
    return dec_int(c.one(key, at), 8)


def check_time(block: int, stamp: float, now: float, before: Dict[str, Any]) -> None:
    if abs(now - stamp) > CLOCK:
        raise Stop("block %d says it was made at %s, and this computer's clock says %s: the node is behind, or one of the clocks is wrong" % (
            block, webdemo.when(stamp), webdemo.when(now)))
    if block <= before["block"] or stamp <= before.get("time", 0):
        raise Stop("block %d is not newer than the published block %d" % (block, before["block"]))


def days_since(before: Dict[str, Any], block: int) -> float:
    """After a week without a refresh, a week's changes are in order."""
    return max(1.0, (block - before["block"]) / 7200)


def subnets(c: Client, at: str, before: Dict[str, Any], days: float) -> List[int]:
    """Every subnet at this block. The node's list has to agree with the chain's own count and with what was there before."""
    ids = c.list_netuids(at)
    counted = dec_int(c.one(prefix("TotalNetworks"), at), 2)
    if len(ids) != counted:
        raise Stop("the node lists %d subnets, the chain counts %d" % (len(ids), counted))
    ids, had = [n for n in ids if n], {s[0] for s in before["subnets"]}
    gone, new = sorted(had - set(ids)), sorted(set(ids) - had)
    for n in gone:
        if c.one(prefix("NetworksAdded") + u16(n), at) not in (None, b"\0"):
            raise Stop("subnet %d is missing from the node's list, but the chain has it" % n)
    if len(gone) > GONE * days or len(new) > NEW * days:
        raise Stop("%d subnets gone (%s) and %d new (%s) since block %d: more than expected" % (
            len(gone), ", ".join(map(str, gone[:9])), len(new), ", ".join(map(str, new[:9])), before["block"]))
    print("%d subnets; gone since block %d: %s; new: %s" % (len(ids), before["block"], gone or "none", new or "none"))
    return ids


def odd(m: Metagraph) -> Optional[str]:
    """What is unusual enough to ask another node, or None. A value the node left out would show here."""
    if len(set(m.hotkeys)) != m.n:
        return "%d uids share %d hotkeys" % (m.n, len(set(m.hotkeys)))
    if not m.stake.sum() > 0 or m.last_epoch is None or not 0 <= m.block - m.last_epoch < 400_000:
        return "no stake, or no epoch for weeks"
    if (m.registered_at > m.block).any() or not (m.registered_at > 0).any():
        return "impossible blocks of registration"
    for name in ("incentive", "dividends"):
        for total in ([float(x.incentive.sum()) for x in m.mechanisms] if m.mechanisms and name == "incentive" else [float(getattr(m, name).sum())]):
            if total != 0 and abs(total - 1) > 0.02:
                return "the shares of %s add up to %.3f" % (name, total)
    if m.emission_split is None or not 0.3 < sum(m.emission_split) < 1 + 1e-9:
        return "an unusual split of the emission"
    return None


def subnet(c: Polite, n: int, at: str) -> Tuple[Any, Optional[str]]:
    """(the subnet, what is odd about it), or (why it cannot be calculated, None)."""
    asked, unset = c.asked.copy(), c.unset.copy()
    try:
        m = fetch_metagraph(n, client=c, at=at)
        m = Metagraph.from_dict(json.loads(json.dumps(m.to_dict())))        # rounded as in a snapshot file, which is what others compare with
        forecast(m)
    except UnknownSubnet:
        return "it has no uids yet", None
    except CannotSimulate:
        return "it follows rules this page does not know yet", None
    holes = [x for x in ALWAYS if c.unset[x] > unset[x]]
    c.bare.update(x for x in SOME if c.asked[x] - asked[x] == c.unset[x] - unset[x] > 0)
    return m, "%s not set" % ", ".join(holes) if holes else odd(m)


def check_values(c: Polite, count: int) -> None:
    for name, most in SOME.items():
        if c.bare[name] > most * count:
            raise Stop("%s is not set on %d of %d subnets: more than there can be" % (name, c.bare[name], count))


def check_sizes(index: Dict[str, Any], before: Dict[str, Any], data: str, days: float) -> List[int]:
    """Returns the subnets that have lost their votes or their name, to ask another node about them."""
    old = {s[0]: s for s in before["subnets"]}
    small = [s[0] for s in index["subnets"] if len(old.get(s[0], ())) > 4 and s[3] < 0.5 * old[s[0]][3]]
    if len(small) > GONE * days:
        raise Stop("subnets %s lost more than half of their uids" % ", ".join(map(str, small[:9])))
    for name, col in (("uids", 3), ("voting validators", 4)):
        if all(len(s) > 4 for s in before["subnets"]):
            now, was = (sum(s[col] for s in x["subnets"]) for x in (index, before))
            if not RANGE[0] ** days * was <= now <= RANGE[1] ** min(days, 30) * was:
                raise Stop("%d %s in all, and %d in the published data" % (now, name, was))
    mute = [s[0] for s in index["subnets"] if s[4] == 0 and len(old.get(s[0], ())) > 4 and old[s[0]][4] > 0]
    if len(mute) > GONE * days:
        raise Stop("subnets %s have lost all their votes" % ", ".join(map(str, mute[:9])))
    names = set(os.listdir(data))
    want = {"%d.js" % s[0] for s in index["subnets"]} | {"index.js"}
    if names != want:
        raise Stop("files and list differ: %s" % sorted(names ^ want)[:9])
    total = sum(os.path.getsize(os.path.join(data, x)) for x in names)
    if not BYTES[0] < total < BYTES[1]:
        raise Stop("the data have %d bytes" % total)
    return mute + [s[0] for s in index["subnets"] if not s[1] and s[0] in old and old[s[0]][1]]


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


def check_results(ids: List[int], asked: Dict[int, str], block: int, at: str, data: str, c: Polite, work: str) -> int:
    """Read these subnets again from another node. It has to give the same files, and for ``ids`` the command line has to say the same as the
    page. ``asked``: more subnets, and why."""
    compared = 0
    for n in sorted(set(ids) | set(asked)):
        path = os.path.join(data, "%d.js" % n)
        m, strange = subnet(c, n, at)
        if not os.path.exists(path) or not isinstance(m, Metagraph):
            if os.path.exists(path) or m != asked.get(n):
                raise Stop("subnet %d: another node says something else (%s)" % (n, m if isinstance(m, str) else strange or "nothing unusual"))
            print("subnet %d is left out: %s, and another node says the same" % (n, m))
            continue
        d = webdemo.read(path)
        again = json.loads(webdemo.dump(webdemo.page_file(m, lint(m))))
        if again != d:
            raise Stop("subnet %d: another node gives other values (%s)" % (n, ", ".join(sorted(k for k in d if d[k] != again.get(k)))))
        print("subnet %d: another node says the same%s" % (n, "" if n not in asked else ", which was asked because of: " + asked[n]))
        if n not in ids or strange:
            continue
        snap = os.path.join(work, "again-%d.json.gz" % n)
        save_snapshot(m, snap)
        scan = command("scan", "--snapshot", snap, "--format", "json")
        if (scan["score"], sorted((f["code"], f["severity"]) for f in scan["findings"])) != (
                d["score"], sorted((f["code"], f["severity"]) for f in d["findings"] if f["code"] != webdemo.NOTHING)):
            raise Stop("subnet %d: the command line finds something else than the page shows" % n)
        for change in webdemo.choices(webdemo.unpack(d).params):
            js = page(path, list(change), 2)
            text = ["%s=%s" % (k, v if isinstance(v, str) else "on" if v else "off") for k, v in change]
            cli = command("forecast", "--snapshot", snap, "--epochs", "2", "--format", "json", *[x for t in text for x in ("--set", t)])
            for who, name in (("validators", "dividends"), ("validators", "validator_trust"), ("miners", "incentive")):
                for row in cli[who]:
                    compared += 1
                    if abs(row[name]["changed"] - js[name][row["uid"]]) > SAME:
                        raise Stop("subnet %d uid %d: %s is %.6f on the command line and %.6f on the page (%s)" % (
                            n, row["uid"], name, row[name]["changed"], js[name][row["uid"]], text or "as set"))
    return compared


def refresh(site: str, before: Dict[str, Any], network: str, second: str, clock: Callable[[], float] = time.time,
            forecasts: Optional[str] = None, **polite: Any) -> Dict[str, Any]:
    if os.path.exists(site):
        raise Stop("%s exists already" % site)
    c = Polite(network, **polite)
    # Next to the site, so that the last step is a rename: all of it or nothing, and never into a directory that has appeared meanwhile.
    with tempfile.TemporaryDirectory(prefix=".refresh-", dir=os.path.dirname(os.path.abspath(site))) as work:
        at, block = c.head()
        stamp = number(c, twox128("Timestamp") + twox128("Now"), at) / 1000
        check_time(block, stamp, clock(), before)
        days = days_since(before, block)
        ids = subnets(c, at, before, days)
        kinds: Dict[int, Dict[str, bool]] = {}
        asked: Dict[int, str] = {}
        left: List[List[Any]] = []
        book: Dict[int, Dict[str, Any]] = {}

        def read():
            for n in ids:
                m, strange = subnet(c, n, at)
                if strange or isinstance(m, str):
                    asked[n] = strange or m
                    print("subnet %d: %s" % (n, asked[n]))
                if isinstance(m, str):
                    left.append([n, m])
                else:
                    kinds[n] = {"null": m.null_consensus, "several": bool(m.mechanisms)}
                    if forecasts:
                        try:
                            book[n] = ledger.standing(m)
                        except ValueError as ex:         # the page can do without this one, and so can the ledger
                            print("subnet %d: no forecast for the ledger (%s)" % (n, ex))
                    yield m
                if len(left) > LEFT or len(asked) > ODD:
                    raise Stop("too many subnets look odd or cannot be calculated (%s)" % "; ".join("%d: %s" % x for x in list(asked.items())[:5]))

        new = os.path.join(work, "site")
        data = os.path.join(new, "try", "data")
        shutil.copytree(os.path.join(ROOT, "docs"), new)
        shutil.rmtree(data)
        index = webdemo.write(read(), stamp, data, left=left)
        print("%d subnets at block %d (%s), %d requests" % (len(index["subnets"]), block, index["when"], c.calls))
        check_values(c, len(index["subnets"]))
        for n in check_sizes(index, before, data, days):
            asked.setdefault(n, "no votes or no name any more")
        if len(asked) > ODD:
            raise Stop("too many subnets look odd: %s" % ", ".join(map(str, sorted(asked))))
        other = Polite(second, **polite)                 # made now, because its time starts now
        print("%d numbers compared, %d requests to the other node" % (check_results(sample(kinds, block), asked, block, at, data, other, work), other.calls))
        if forecasts:
            ledger.write(os.path.join(forecasts, "%d.json" % block), block, stamp, book)
        os.rename(new, site)
    return index


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("site", help="directory to create, with the site to publish")
    ap.add_argument("--previous", default=os.path.join(ROOT, "docs", "try", "data", "index.js"), metavar="FILE",
                    help="try/data/index.js of the page that is published now (default: the one in the repository)")
    ap.add_argument("--network", default="finney", help="node to read from")
    ap.add_argument("--second", default="archive", help="another node, to read a few subnets again")
    ap.add_argument("--forecasts", metavar="DIR", help="also write the forecasts of the day into this directory, for the ledger")
    a = ap.parse_args(argv)
    try:
        refresh(a.site, webdemo.read(a.previous), a.network, a.second, forecasts=a.forecasts)
    except (Stop, SystemExit, RpcError, CannotSimulate, LookupError, TypeError, ValueError, ArithmeticError, OSError, subprocess.SubprocessError) as ex:
        print("Not refreshed: %s. What is published stays." % str(ex).rstrip("."), file=sys.stderr)
        return 1
    print("ready to publish: %s" % a.site)
    return 0


if __name__ == "__main__":
    sys.exit(main())
