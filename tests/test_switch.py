"""The real switch that README and page show: the forecast from the block before it is what the files say, and close to the chain."""
import importlib.util
import json
import os

import numpy as np
import pytest

from subnetlint.cli import main
from subnetlint.forecast import forecast
from subnetlint.model import load_snapshot

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
DATA = os.path.join(ROOT, "docs", "data", "switches-2026-12-24.csv")
SNAPSHOT = os.path.join(ROOT, "examples", "real-switch", "subnet-27.json.gz")
TOOL = os.path.join(ROOT, "tools", "switchtest.py")
if not all(map(os.path.exists, (DATA, SNAPSHOT, TOOL))):
    pytest.skip("these files are in the repository, not in the source package", allow_module_level=True)

spec = importlib.util.spec_from_file_location("switchtest", TOOL)
switchtest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(switchtest)
ROWS = [r for r in switchtest.rows(DATA) if r["netuid"] == 27]


def test_the_forecast_in_the_file_is_the_forecast():
    m = load_snapshot(SNAPSHOT)
    assert m.block == 9540497 and not m.params.yuma3
    for k in (1, 5, 20, 150):
        f = forecast(m, [("yuma3", True)], epochs=k)
        mine = [r for r in ROWS if r["payout"] == k]
        assert len(mine) == (m.dividends >= 0.01).sum() == 9
        for r in mine:
            got = [x[r["uid"]] for x in (m.dividends, f.new.dividends, f.base.dividends)]
            assert np.abs(np.array(got) - [r["before"], r["forecast"], r["unchanged"]]).max() < 1e-6


def test_how_close_it_came():
    first = [r for r in ROWS if r["payout"] == 1]
    assert max(abs(r["forecast"] - r["chain"]) for r in first) < 0.0002 and max(abs(r["unchanged"] - r["chain"]) for r in first) > 0.31
    day = [r for r in ROWS if r["payout"] <= 20]
    assert len(day) == 180 and max(abs(r["forecast"] - r["chain"]) for r in day) < 0.0085


def test_the_payout_event_is_found_in_the_block():
    """What a block's events look like around it: other events with the same subnet, and one list per mechanism."""
    def event(kind, netuid, amounts):
        return bytes([0, 1, 0, 0, 0, 7, kind]) + netuid.to_bytes(2, "little") + bytes([len(amounts) << 2]) + b"".join(int(x * 1e9).to_bytes(8, "little") for x in amounts)
    a, b, other = [0.5, 0, 12.25], [0, 3, 1], [9, 9, 9]
    block = event(91, 67, other) + event(91, 68, a) + bytes([0, 1, 0, 0, 0, 7, 12, 68, 0, 1]) + event(91, 68 + 4096, b)
    assert switchtest.paid(block, [68], 3).tolist() == a
    assert switchtest.paid(block, [68, 68 + 4096], 3).tolist() == [0.5, 3, 13.25]
    for ids, n, text in (([69], 3, block), ([68], 4, block), ([68], 3, block + event(91, 68, a))):      # no such subnet, another size, two of them
        with pytest.raises(SystemExit, match="payout events"):
            switchtest.paid(text, ids, n)
    assert switchtest.misplaced(np.array([1., 1.]), np.array([1., 1., 2.])) == 0.25 and switchtest.misplaced(np.zeros(2), np.zeros(2)) == 0


SHARES = os.path.join(ROOT, "docs", "data", "miners-share-2026-12-24.csv")


def test_the_test_of_the_miners_share_says_what_the_table_says():
    """The numbers in the texts, counted again from the file with every case."""
    every = switchtest.rows(SHARES)
    paid = [r for r in every if r["chain"] is not None]
    assert len(every) == 4 * 114 and len({(r["netuid"], r["change_block"]) for r in every}) == 114 and len({r["netuid"] for r in every}) == 62
    assert all(r["note"] for r in every if r["chain"] is None)

    def total(r, by="forecast"):
        return abs(r[by] - r["chain"]) <= 0.01 * max(r[by], r["chain"])

    def line(name, some):
        n = [len(some), sum(map(total, some)), sum(total(r, "unchanged") for r in some)] + [
            sum(r[x] <= 0.05 for r in some) for x in ("misplaced", "misplaced_unchanged", "misplaced_same_scores")]
        return "| %s | %d | %d | %d | %d | %d | %d |" % tuple([name] + n)
    with open(os.path.join(ROOT, "docs", "FINDINGS.md"), encoding="utf-8") as fh:
        text = " ".join(fh.read().replace("**", "").split())
    second = [r for r in paid if r["payout"] == 2]
    for k in (1, 2, 5, 20):
        assert line(str(k), [r for r in paid if r["payout"] == k]) in text
    assert line("2, 5 points or more", [r for r in second if abs(r["share_after"] - r["share_before"]) >= 0.05 - 1e-9]) in text
    now = [r for r in second if not r["note"]]
    assert (len(now), sum(map(total, now)), sum(not total(r) for r in second if r["note"])) == (100, 98, 7) and "98 of 100 were right" in text
    late = [r["misplaced_with_the_votes_before_the_payout"] for r in second if r["misplaced"] > 0.05]
    assert (len(late), sum(x <= 0.05 for x in late)) == (29, 25) and "Of the 29 misses" in text                # 25: four totals and 21 lists
    first = [r for r in every if r["payout"] == 1]
    right = [sum(abs(r[x + "_forecast"] - r[x + "_set"]) <= 0.01 for r in first) for x in ("validators", "owner")]
    assert right == [42, 44] and "right within a point in 42 and the owner's in 44" in text
    for name in ("README.md", os.path.join("docs", "try", "index.html")):
        with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
            assert "99 of 108" in " ".join(fh.read().split())


def test_one_case_of_the_miners_share_from_its_snapshot():
    m = load_snapshot(os.path.join(ROOT, "examples", "real-switch", "subnet-91.json.gz"))
    want = [r for r in switchtest.rows(SHARES) if r["netuid"] == 91]
    assert m.block == 9568783 and [r["payout"] for r in want] == [1, 2, 5, 20]
    for r in want:
        alpha = m.earned() * r["chain"] / 20                   # what the chain paid went by the scores of the last payout
        got = dict(zip(switchtest.SPLIT, switchtest.split_row(m, 9568784, [0, 0, r["owner_set"], r["validators_set"], 0.4], r["payout"], r["block"], 360, alpha)))
        for name in ("share_before", "forecast", "unchanged", "chain", "validators_forecast", "owner_forecast"):
            assert float(got[name]) == pytest.approx(r[name], rel=1e-4), name
        assert float(got["misplaced"]) < 1e-4 and abs(r["forecast"] - r["chain"]) < 0.01


def test_readme_and_page_show_these_numbers(capsys):
    big = {r["payout"]: r for r in ROWS if r["uid"] == 112}
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
        readme = fh.read()
    with open(switchtest.PAGE, encoding="utf-8") as fh:
        page = fh.read()
    for k in (1, 5, 10, 20):
        for v in (big[k]["forecast"], big[k]["chain"]):
            assert "%.2f%%" % (100 * v) in readme and "%.2f%%" % (100 * v) in page
    assert switchtest.chart(switchtest.rows(DATA)) in page
    assert main(["forecast", "--snapshot", SNAPSHOT, "--set", "yuma3=on", "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert any("--epochs 150" in n for n in d["notes"])
    assert "%.2f" % (100 * next(v for v in d["validators"] if v["uid"] == 112)["dividends"]["changed"]) == "78.31"
