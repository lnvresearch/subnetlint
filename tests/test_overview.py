"""The page over many subnets, subnet names, and pay in tokens."""
import json
import re

import numpy as np
import pytest

from subnetlint import chain as C
from subnetlint import lint
from subnetlint.cli import main
from subnetlint.forecast import forecast, render_forecast
from subnetlint.model import load_snapshot, save_snapshot
from subnetlint.report import render_overview
from subnetlint.sim import synthetic
from fake_chain import FakeClient, build_storage


def subnet(netuid=7, name="", **kw):
    m = synthetic(seed=netuid, **kw)
    m.netuid, m.name, m.owner_uids, m.network = netuid, name, [], "finney"
    m.emission = np.where(m.incentive + m.dividends > 0, 1.0, 0.0)
    m.emission *= 295.2 / m.emission.sum()              # one epoch of 360 blocks at 0.82 alpha a block
    return m


def test_names_come_from_the_chain_and_are_cleaned():
    m = synthetic(n=20, validators=4)
    st = build_storage(m, [bytes([i + 1]) * 32 for i in range(m.n)])
    raw = "  Evil\n\x1b[31m‮Name ".encode()
    st[C.netuid_key("SubnetIdentitiesV3", m.netuid)] = bytes([len(raw) << 2]) + raw + b"\x00" * 7
    assert C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block)).name == "Evil [31mName"
    assert C.dec_name(None) == C.dec_name(b"\x00") == ""
    long = "é" * 60
    assert C.dec_name(C.struct.pack("<H", (len(long.encode()) << 2) | 1) + long.encode()) == "é" * 40


def test_name_is_kept_and_shown(tmp_path, capsys):
    p = str(tmp_path / "s.json.gz")
    save_snapshot(subnet(name="Zürich"), p)
    assert load_snapshot(p).name == "Zürich"
    assert main(["scan", "--snapshot", p]) == 0
    assert "subnet 7 Zürich (finney)" in capsys.readouterr().out


def test_overview_page(tmp_path):
    reps = [lint(subnet(9, "<script>alert(1)</script>", scenarios=["whale"])), lint(subnet(3, "Three"))]
    page = render_overview(reps)
    assert "<script" not in page and "&lt;script&gt;" in page
    assert page.index('id="sn3"') < page.index('id="sn9"')
    linked = set(re.findall(r'href="#(SL\d+)"', page))
    assert linked and all('id="%s"' % c in page for c in linked)
    assert "1 of 2</b>" in page                     # one subnet of the two has a whale
    assert not re.search(r'(src|href)="(?!#)', page)


def test_survey_of_recorded_snapshots(tmp_path, capsys):
    d = tmp_path / "snaps"
    d.mkdir()
    for k in (3, 9):
        save_snapshot(subnet(k), str(d / ("sn%d.json.gz" % k)))
    out, js = str(tmp_path / "all.html"), str(tmp_path / "all.json")
    assert main(["survey", "--snapshots", str(d), "--html", out, "--json", js]) == 0
    assert "SN3 " in capsys.readouterr().out and len(json.load(open(js))) == 2
    assert 'id="sn9"' in open(out).read()
    assert main(["survey", "--snapshots", str(tmp_path / "none")]) == 1
    assert main(["survey", "--snapshots", str(d), "--netuids", "3"]) == 1


def test_pay_in_tokens():
    m = subnet()
    inc, div = m.alpha_per_day(m.incentive, m.dividends)
    assert inc.sum() == pytest.approx(0.82 * 7200 / 2, rel=1e-6) and div.sum() == pytest.approx(inc.sum())
    uid, miner = int(m.validators()[0]), int(m.miners()[-1])
    fc = forecast(m, uid=uid, weights={miner: 1.0})
    row = next(v for v in fc.to_dict()["validators"] if v["uid"] == uid)
    assert row["alpha_per_day"]["now"] == pytest.approx(row["dividends"]["now"] * 2952, rel=1e-3)
    assert "alpha a day for the hotkey" in render_forecast(fc)
    m.network = "synthetic"
    assert m.alpha_per_day(m.incentive, m.dividends)[1].sum() == 0
    assert "alpha a day" not in render_forecast(forecast(m, uid=uid, weights={miner: 1.0}))


def test_burn_is_told_in_tokens():
    m = subnet()
    top = int(np.argmax(m.incentive))
    m.owner_uids = [top]
    m.incentive[top] = 1.0
    m.incentive /= m.incentive.sum()
    f = next(f for f in lint(m).findings if f.code == "SL104")
    assert "(about {:,.0f} alpha a day)".format(0.82 * 7200 / 2 * m.incentive[top]) in f.message
