"""tools/ledger.py: forecasts are written down before a change, never edited, and compared by the rules, misses included."""
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys

import numpy as np
import pytest

from subnetlint import chain as C
from subnetlint.forecast import forecast
from subnetlint.model import load_snapshot
from subnetlint.sim.gen import synthetic

from fake_chain import vec

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
TOOLS, REAL = os.path.join(ROOT, "tools"), os.path.join(ROOT, "examples", "real-switch")
if not os.path.exists(os.path.join(TOOLS, "ledger.py")) or not shutil.which("git"):
    pytest.skip("needs the repository and git", allow_module_level=True)
sys.path.insert(0, TOOLS)
spec = importlib.util.spec_from_file_location("ledger", os.path.join(TOOLS, "ledger.py"))
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)
switchtest = ledger.switchtest
T0 = 1_800_000_000                                      # when block 0 was made, in this file


def payout_event(netuid, amounts):
    return bytes([0, 1, 0, 0, 0, 7, 91]) + C.u16(netuid) + (bytes([len(amounts) << 2]) if len(amounts) < 64 else C.u16(len(amounts) << 2 | 1)) + b"".join(
        int(round(x * 1e9)).to_bytes(8, "little") for x in amounts)


def test_the_forecast_is_the_one_of_the_command_line():
    for m in (load_snapshot(os.path.join(REAL, "subnet-27.json.gz")), load_snapshot(os.path.join(ROOT, "tests", "fixtures", "epoch-sn44.json.gz"))):
        d = json.loads(json.dumps(ledger.standing(m)))
        for k in ledger.PAYOUTS:
            for name, new in (("miners_share", None), ("yuma3", not m.params.yuma3), ("liquid_alpha", not m.params.liquid_alpha), ("consensus_mode", "null")):
                f = forecast(m, [] if new is None else [(name, new)], epochs=k).result
                for who, x in (("miners", f.incentive), ("validators", f.dividends)):
                    assert np.abs(ledger.unpack(ledger.told(d, name, new, who, k), m.n) - x).max() <= 0.51e-6, (m.netuid, name, k)


def test_two_real_changes_give_what_the_published_tables_have():
    m = load_snapshot(os.path.join(REAL, "subnet-27.json.gz"))
    d = json.loads(json.dumps(ledger.standing(m)))
    for k in ledger.PAYOUTS:
        rows = [r for r in switchtest.rows(os.path.join(ROOT, "docs", "data", "switches-2026-12-24.csv")) if (r["netuid"], r["payout"]) == (27, k)]
        chain = np.zeros(m.n)
        for r in rows:
            chain[r["uid"]] = r["chain"]
        raw = {"SubnetworkN": C.u16(m.n), "Dividends": vec(np.rint(chain * 65535).astype(int).tolist(), "<H")}
        got = ledger.compare({"netuid": 27, "what": "yuma3", "after": True}, d, k, rows[0]["block"], 360, raw)
        top = next(r for r in rows if r["uid"] == 112)
        assert (got["uid"], got["validators"], got["right"]) == (112, 9, True) and got["forecast"] == pytest.approx(top["forecast"], abs=1e-6)
        assert got["off"] == pytest.approx(max(abs(r["forecast"] - r["chain"]) for r in rows), abs=1e-5)
    m = load_snapshot(os.path.join(REAL, "subnet-91.json.gz"))
    d = json.loads(json.dumps(ledger.standing(m)))
    change = {"netuid": 91, "what": "miners_share", "block": 9568784, "last_epoch": m.last_epoch, "before": m.emission_split, "after": [0, 0, .17, .4, .4]}
    for want in [r for r in switchtest.rows(switchtest_shares()) if r["netuid"] == 91 and r["payout"] in ledger.PAYOUTS]:
        raw = {"SubnetworkN": C.u16(m.n), "MechanismCountCurrent": b"\1", "events": payout_event(91, (m.earned() * want["chain"] / 20).tolist())}
        got = ledger.compare(change, d, want["payout"], want["block"], 360, raw)
        assert got["forecast"] == pytest.approx(want["forecast"], rel=1e-5) and got["chain"] == pytest.approx(want["chain"], rel=1e-4)     # the event is made from u16 scores
        assert got["right"] and got["total_right"] and got["total_right_if_nothing_changed"] == (want["payout"] == 1)


def test_no_change_is_only_claimed_for_blocks_that_were_looked_at():
    assert "No owner" not in ledger.table([]) and "between the first forecast and block 1700." in ledger.table([], 1700)


def switchtest_shares():
    return os.path.join(ROOT, "docs", "data", "miners-share-2026-12-24.csv")


def test_a_miss_is_a_miss():
    d = json.loads(json.dumps(ledger.standing(load_snapshot(os.path.join(REAL, "subnet-91.json.gz")))))
    change = {"netuid": 91, "what": "miners_share", "block": 10, "last_epoch": 0, "before": [0, 0, .18, .41, .41], "after": [0, 0, .18, .42, .4]}
    pay = np.zeros(d["n"])
    pay[ledger.unpack(d["last"]["miners"], d["n"]).argmin()] = 144
    got = ledger.compare(change, d, 2, 720, 360, {"SubnetworkN": C.u16(d["n"]), "MechanismCountCurrent": b"\1", "events": payout_event(91, pay.tolist())})
    assert got["total_right"] and not got["right"] and not got["right_with_last_scores"] and got["misplaced"] > 0.9
    row = dict(change, name="<b>x</b>", time=T0 + 10800, committed=T0, forecast=5, payouts={"2": got})
    text = ledger.table([row]) + ledger.summary([row])
    assert "Miss:" in text and "Right:" not in text and "&lt;b&gt;x" in text and "<b>x" not in text and "<b>0 of 1</b>" in text and "41% &rarr; 40%" in text and "3 h earlier" in text


# ---- a small chain, and a branch with a history ---------------------------------------------------------------------------

class Chain:
    """One subnet, a payout every 100 blocks, a block every 12 seconds. ``settings``: block -> the miners' share from then on."""

    def __init__(self, m, settings, top):
        self.m, self.settings, self.top, self.down = m, settings, top, False

    def head(self):
        return self.hash_of(self.top), self.top

    def hash_of(self, block):
        if self.down:
            raise C.RpcError("rate limited")
        assert block <= self.top
        return "0x%d" % block

    def list_netuids(self, at):
        return [0, self.m.netuid]

    def share(self, b):
        return self.settings[max(x for x in self.settings if x <= b)]

    def query(self, keys, at):
        b, n = int(at[2:]), self.m.netuid
        last = b // 100 * 100
        calls = [x for x in self.settings if 0 < x <= b]
        alpha = self.m.earned() * sum(map(self.share, range(last - 100, last))) * self.m.alpha_per_block         # gathered block by block
        known = {C.netuid_key("SubnetEmissionWeights", n): vec([int(x * 2 ** 64) for x in (0, 0, .18, .82 - self.share(b), self.share(b))], "<Q"),
                 ledger.call_key(n, 0x27): struct.pack("<Q", max(calls)) if calls else None, C.twox128("Timestamp") + C.twox128("Now"): struct.pack("<Q", 1000 * (T0 + 12 * b)),
                 C.netuid_key("LastEpochBlock", n): struct.pack("<Q", last), C.netuid_key("Tempo", n): C.u16(100), C.netuid_key("SubnetworkN", n): C.u16(self.m.n),
                 switchtest.EVENTS: payout_event(n, alpha.tolist())}
        return [known.get(k) for k in keys]


@pytest.fixture
def subnet():
    m = synthetic(24, 4, seed=3)
    m.netuid, m.name, m.block, m.last_epoch, m.params.tempo, m.alpha_per_block, m.emission_split = 7, "Seven", 1000, 1000, 100, 1.0, [0, 0, .18, .41, .41]
    m.last_update[:], m.registered_at[:] = 990, 1
    m.incentive = forecast(m).result.incentive
    return m


def commit(where, seconds, name="x"):
    when = "%d +0000" % seconds
    env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.org", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run("git add -A && git commit -q -m x", shell=True, cwd=str(where), env=env, check=True)


@pytest.fixture
def branch(tmp_path, subnet):
    where = tmp_path / "ledger"
    (where / "forecasts").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(where)], check=True)
    (where / "rows.json").write_text('{"looked_at":0,"rows":[]}\n')
    commit(where, T0)
    ledger.write(str(where / "forecasts" / "1000.json"), 1000, T0 + 12000, {7: ledger.standing(subnet)})
    commit(where, T0 + 12 * 1050)                        # the forecast of block 1000 was committed when block 1050 was made
    return where


def test_from_a_change_to_its_row(branch, subnet):
    node = Chain(subnet, {0: .41, 1030: .5, 1205: .3, 1215: .41, 1520: .2}, 1700)
    ledger.main(["score", str(branch)], lambda: node)
    book = ledger.load(str(branch))
    got = [(r["block"], round(r["before"][4], 6), round(r["after"][4], 6), r["forecast"], sorted(r["payouts"]), r.get("ended")) for r in book["rows"]]
    assert got == [(1205, .5, .3, 1000, [], "the setting was changed again before payout 1"),      # undone two minutes later, and still a row
                   (1215, .3, .41, 1000, ["1", "2"], None), (1520, .41, .2, 1000, ["1"], None)]     # and none for block 1030, before the commit
    assert book["looked_at"] == 1700 and all(p["right"] for r in book["rows"] for p in r["payouts"].values())
    assert all(p["total_right"] for r in book["rows"][1:] for k, p in r["payouts"].items() if (r["block"], k) != (1215, "1"))      # two changes in one epoch
    rows = (branch / "rows.json").read_text()
    node.down = True
    ledger.main(["score", str(branch)], lambda: node)      # a bad day changes nothing
    assert (branch / "rows.json").read_text() == rows
    node.down, node.top = False, 3600
    ledger.main(["score", str(branch)], lambda: node)
    done = ledger.load(str(branch))["rows"]
    assert [sorted(r["payouts"]) for r in done] == [[], ["1", "2"], ["1", "2", "20"]] and "before payout 20" in done[1]["ended"]


def test_a_forecast_that_was_touched_stops_everything(branch):
    path = branch / "forecasts" / "1000.json"
    assert list(ledger.committed(str(branch))) == [1000]
    with pytest.raises(SystemExit, match="never changed"):
        ledger.write(str(path), 1000, 0, {})
    path.write_text(path.read_text().replace("Seven", "Eight"))
    with pytest.raises(SystemExit, match="is changed"):
        ledger.main(["check", str(branch)])
    commit(branch, T0 + 99999)
    with pytest.raises(SystemExit, match="after it was committed"):
        ledger.main(["score", str(branch)], lambda: None)
    path.unlink()
    commit(branch, T0 + 199999)
    with pytest.raises(SystemExit, match="after it was committed"):
        ledger.main(["check", str(branch)])


def test_the_page(branch, subnet, tmp_path):
    page = tmp_path / "index.html"
    shutil.copy(os.path.join(ROOT, "docs", "ledger", "index.html"), str(page))
    ledger.write(str(branch / "forecasts" / "2000.json"), 2000, T0, {7: ledger.standing(subnet)})
    ledger.main(["page", str(branch), str(page), str(branch / "forecasts" / "2000.json")])
    text = page.read_text(encoding="utf-8")
    assert "2 sets of forecasts committed so far" in text and "No owner" not in text and "The first rows appear" in text and "This copy has no rows" not in text
    ledger.main(["score", str(branch)], lambda: Chain(subnet, {0: .41, 1210: .3}, 3600))
    ledger.main(["page", str(branch), str(page)])
    text = page.read_text(encoding="utf-8")
    assert text.count("<b>1 of 1</b>") == 3 and "Seven" in text and "One set" not in text.replace("One set of forecasts committed so far", "") and "No owner" not in text
    assert re.search(r"<!-- rows -->.*<!-- /rows -->", text, re.S)


def test_the_comparison_with_the_chains_own_code_says_what_its_table_says():
    import csv
    with open(os.path.join(ROOT, "docs", "data", "dryfork-2026-12-26.csv"), newline="") as fh:
        rows = [r for r in csv.DictReader(fh)]
    cases = [r for r in rows if not r["note"]]
    off = [max(int(r["incentive_steps"]), int(r["dividends_steps"])) for r in cases]
    assert (len(cases), off.count(0), off.count(1), len(rows) - len(cases), sum(r["moved"] == "0" for r in cases)) == (16, 12, 1, 4, 3)
    rest = [r for r, x in zip(cases, off) if x > 1]
    assert {r["netuid"] for r in rest} == {"13"} and len(rest) == 3 and {r["steps_with_them"] for r in rest} == {"0"} and max(off) == 48
    with open(os.path.join(ROOT, "docs", "FINDINGS.md"), encoding="utf-8") as fh:
        text = fh.read()
    assert text.count("| Yuma3 on |") == 5 and "0.07" in text and round(100 * 48 / 65535, 2) == 0.07
    for r, x in zip(cases, off):
        assert re.search(r"\| %s, %s \| .* \| %s \| %d[ |]" % (r["netuid"], r["epoch"], r["moved"], x), text), r


def test_changes_are_read_as_dryfork_writes_them():
    from importlib import import_module
    d = import_module("dryforktest")
    m = load_snapshot(os.path.join(ROOT, "tests", "fixtures", "epoch-sn44.json.gz"))
    assert d.changed(m, "--set yuma3_enabled=on")[1] == [("yuma3", True)] and d.changed(m, "--split miner=33") is None
    assert d.changed(m, "--set activity_cutoff_factor=1000")[1] == [("activity_cutoff", m.params.tempo)]
    assert d.changed(m, "--set mechanism_split=32768,32767")[0].mechanism_split == [32768 / 65535, 32767 / 65535]
    u = int(m.weights.any(axis=1).nonzero()[0][0])
    quiet = d.changed(m, "--silence %d" % u)[0]
    assert not quiet.weights[u].any() and m.weights[u].any() and quiet.last_update[u] == 0


def test_a_forecast_of_no_pay_is_not_shown_as_half_right():
    """Half of nothing and something is 50%, which looked better than a simple guess that was 96% wrong."""
    p = {"block": 9, "forecast": 0.0, "chain": 4448.88, "misplaced": 0.5, "misplaced_with_last_scores": 0.96106, "right": False}
    text = ledger.cells({"what": "miners_share", "payouts": {"20": p}}, 20)
    assert "Miss:" in text and "no pay for anybody was forecast" in text and "96.1% went elsewhere" in text and "4,449" in text and "50.0%" not in text
