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
