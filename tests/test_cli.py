import json

import pytest

from subnetlint.cli import main
from subnetlint.model import load_snapshot, save_snapshot
from subnetlint.sim import synthetic


def test_sim_json(capsys):
    assert main(["sim", "--scenario", "whale", "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["tool"] == "subnetlint" and any(f["code"] == "SL101" for f in d["findings"])


def test_scan_snapshot_text_and_fail_on(tmp_path, capsys):
    p = str(tmp_path / "s.json.gz")
    save_snapshot(synthetic(scenarios=["whale"]), p)
    assert main(["scan", "--snapshot", p]) == 0
    assert "SL101" in capsys.readouterr().out
    assert main(["scan", "--snapshot", p, "--fail-on", "high"]) == 2
    healthy = str(tmp_path / "h.json")
    save_snapshot(synthetic(seed=0), healthy)
    assert main(["scan", "--snapshot", healthy, "--fail-on", "high"]) == 0


def test_html_report_is_self_contained(tmp_path):
    p, out = str(tmp_path / "s.json"), str(tmp_path / "r.html")
    save_snapshot(synthetic(scenarios=["clones", "stale"]), p)
    assert main(["scan", "--snapshot", p, "--format", "html", "-o", out]) == 0
    h = open(out).read()
    assert h.startswith("<!doctype html>") and "<svg" in h and "SL301" in h
    for bad in ("<script", "http://", "https://", "src=", "<link"):
        assert bad not in h


def test_snapshot_roundtrip(tmp_path):
    m = synthetic(seed=2, scenarios=["sybil"])
    p = str(tmp_path / "x.json.gz")
    save_snapshot(m, p)
    g = load_snapshot(p)
    assert g.hotkeys == m.hotkeys and abs(g.weights - m.weights).max() < 1e-7 and g.axons == m.axons


def test_explain(capsys):
    assert main(["explain", "sl302"]) == 0
    assert "copy" in capsys.readouterr().out.lower()
    assert main(["explain", "nope"]) == 1


def test_previous_snapshot_flag(tmp_path, capsys):
    from subnetlint.sim import synthetic_series
    prev, cur = synthetic_series(scenarios=["copier"], epochs=2)
    a, b = str(tmp_path / "a.json"), str(tmp_path / "b.json")
    save_snapshot(prev, a)
    save_snapshot(cur, b)
    main(["scan", "--snapshot", b, "--previous", a, "--format", "json"])
    assert any(f["code"] == "SL302" for f in json.loads(capsys.readouterr().out)["findings"])


def test_scan_requires_target():
    with pytest.raises(SystemExit):
        main(["scan"])


def test_text_report_respects_width(tmp_path, capsys):
    p = str(tmp_path / "s.json")
    save_snapshot(synthetic(scenarios=["clones", "stale", "whale"]), p)
    main(["scan", "--snapshot", p, "--width", "80", "-v"])
    out = capsys.readouterr().out
    assert max(len(line) for line in out.splitlines()) <= 80
