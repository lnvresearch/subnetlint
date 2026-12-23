import json
import os
import subprocess
import sys

import pytest

from subnetlint import cli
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


def test_mistakes_are_reported_before_the_chain_is_read(tmp_path, capsys, monkeypatch):
    from subnetlint import cli
    monkeypatch.setattr(cli, "fetch_metagraph", lambda *a, **k: pytest.fail("read the chain"))
    w = str(tmp_path / "w.json")
    with open(w, "w") as fh:
        fh.write('{"3": 1}')
    for args, text in ((["scan", "--netuid", "1", "--network", "finny"], "unknown network 'finny'"),
                       (["forecast", "--netuid", "1", "--weights", w], "--uid"),
                       (["forecast", "--netuid", "1", "--mechanism", "1"], "--mechanism"),
                       (["survey", "--netuids", "1,x"], "separated by commas"),
                       (["scan", "--snapshot", w, "--block", "5"], "--block")):
        assert main(args) == 1
        assert text in capsys.readouterr().err


def test_root_is_refused(capsys, monkeypatch):
    from subnetlint import chain, cli
    monkeypatch.setattr(chain.Client, "head", lambda self: ("0x", 5))
    assert cli.main(["scan", "--netuid", "0"]) == 1
    assert "root network" in capsys.readouterr().err


def test_scan_requires_target(capsys):
    assert main(["scan"]) == 1 and "--netuid N or --snapshot FILE" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["scan", "--nonsense"], ["scan", "--netuid", "-1"], ["scan", "--netuid", "70000"], ["scan", "--netuid", "x"],
                                  ["scan", "--netuid", "1", "--fail-on", "terrible"], ["dance"], []])
def test_a_mistyped_command_is_bad_input_not_a_finding(args, capsys):
    with pytest.raises(SystemExit) as ex:
        main(args)
    assert ex.value.code == 1 and "error: " in capsys.readouterr().err


def test_a_subnet_that_does_not_exist_is_bad_input(capsys, monkeypatch):
    from subnetlint import chain
    from fake_chain import FakeClient
    monkeypatch.setattr("subnetlint.cli.Client", lambda *a, **k: FakeClient({}, 5))
    assert main(["scan", "--netuid", "9"]) == 1
    assert "subnet 9 does not exist" in capsys.readouterr().err
    assert issubclass(chain.UnknownSubnet, chain.RpcError)          # as it was reported before 0.4.0


def test_a_broken_snapshot_is_named_and_does_not_stop_a_survey(tmp_path, capsys):
    d = tmp_path / "snaps"
    d.mkdir()
    good, cut, odd = (str(d / x) for x in ("a.json.gz", "b.json.gz", "c.json"))
    m = synthetic()
    save_snapshot(m, good)
    with open(good, "rb") as fh, open(cut, "wb") as out:
        out.write(fh.read()[:900])
    for text in ("{}", "[1, 2]", '{"hotkeys": 3}', "", '{"hotkeys": ["a"], "weights": {"7": [[1, 1]]}}'):
        with open(odd, "w") as fh:
            fh.write(text)
        assert main(["scan", "--snapshot", odd]) == 1
        assert "c.json is not a complete subnetlint snapshot" in capsys.readouterr().err
    assert main(["scan", "--snapshot", cut]) == 1 and "b.json.gz is not a complete" in capsys.readouterr().err
    assert main(["survey", "--snapshots", str(d), "--html", str(tmp_path / "o.html")]) == 1
    got = capsys.readouterr()
    assert "2 of 3 subnets are missing" in got.err and (tmp_path / "o.html").exists()
    assert got.out.count("score") == 1 and got.err.count("skipped") == 2
    assert main(["scan", "--snapshot", str(tmp_path / "none.json")]) == 1 and "No such file" in capsys.readouterr().err


def test_a_snapshot_of_another_subnet_is_refused(tmp_path, capsys):
    p, q = str(tmp_path / "s.json"), str(tmp_path / "q.json")
    m = synthetic()
    save_snapshot(m, p)
    m.netuid += 1
    save_snapshot(m, q)
    n = str(m.netuid - 1)
    assert main(["scan", "--snapshot", p, "--netuid", n]) == 0 and main(["scan", "--snapshot", q, "--netuid", n]) == 1
    assert "is of subnet %d, not of subnet %s" % (m.netuid, n) in capsys.readouterr().err
    assert main(["forecast", "--snapshot", q, "--netuid", n]) == 1 and main(["scan", "--snapshot", q, "--previous", p]) == 1


def test_ctrl_c_is_not_a_traceback(capsys, monkeypatch):
    def stop(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr("subnetlint.cli.fetch_metagraph", stop)
    assert main(["scan", "--netuid", "1"]) == 130 and capsys.readouterr().err.endswith("interrupted\n")


def test_files_cannot_change_what_the_terminal_shows(tmp_path, capsys):
    p = str(tmp_path / "s.json")
    m = synthetic()
    m.name, m.network, m.hotkeys[0] = "a\x1b[2Jb", "x\x1b]0;y\x07", "5\x1b[31mabc"
    save_snapshot(m, p)
    assert main(["scan", "--snapshot", p]) == 0 and "\x1b" not in capsys.readouterr().out


def test_weights_are_printed_in_the_form_forecast_reads(tmp_path, capsys):
    p, w = str(tmp_path / "s.json"), str(tmp_path / "w.json")
    m = synthetic()
    save_snapshot(m, p)
    assert main(["weights", "--snapshot", p, "--uid", "0", "-o", w]) == 0
    assert main(["forecast", "--snapshot", p, "--uid", "0", "--weights", w, "--current", w, "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    mine = next(v for v in d["validators"] if v["uid"] == 0)
    assert mine["validator_trust"]["now"] == mine["validator_trust"]["changed"]
    assert main(["weights", "--snapshot", p, "--uid", str(int(m.miners()[0]))]) == 1


def test_text_report_respects_width(tmp_path, capsys):
    p = str(tmp_path / "s.json")
    m = synthetic(scenarios=["clones", "stale", "whale"])
    m.emission_split, m.alpha_per_block = [0.1, 0.1, 0.18, 0.5, 0.12], 1.0
    save_snapshot(m, p)
    main(["scan", "--snapshot", p, "--width", "80", "-v"])
    out = capsys.readouterr().out
    assert max(len(line) for line in out.splitlines()) <= 80


def test_an_output_that_cannot_be_written_is_found_out_first(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("subnetlint.cli.fetch_metagraph", lambda *a, **k: pytest.fail("the chain was read"))
    bad = str(tmp_path / "missing" / "x.json")
    for args in (["scan", "--netuid", "1", "-o", bad], ["snapshot", "--netuid", "1", "-o", bad], ["scan", "--netuid", "1", "--save", str(tmp_path)],
                 ["survey", "--netuids", "1", "--json", bad], ["weights", "--netuid", "1", "--uid", "0", "-o", bad]):
        assert main(args) == 1 and "cannot write to" in capsys.readouterr().err


@pytest.mark.parametrize("field,value", [("last_epoch", "soon"), ("emission_split", [0, None, 0, 0, 1]), ("owner_uids", [9999]), ("axons", ["x"])])
def test_damaged_snapshots_are_refused(tmp_path, capsys, field, value):
    p = tmp_path / "s.json"
    save_snapshot(synthetic(), str(p))
    p.write_text(json.dumps(dict(json.loads(p.read_text()), **{field: value})))
    assert main(["scan", "--snapshot", str(p)]) == 1 and "not a complete subnetlint snapshot" in capsys.readouterr().err


def test_the_command_itself(tmp_path):
    """Exit codes survive a closed pipe, and a name in any script survives a terminal without it."""
    p = str(tmp_path / "s.json.gz")
    m = synthetic(scenarios=["whale"])
    m.name = "ho\u03c4"
    save_snapshot(m, p)
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONPATH=os.pathsep.join(sys.path))
    cmd = [sys.executable, "-m", "subnetlint", "scan", "--snapshot", p, "--fail-on", "high"]
    r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE)
    assert r.returncode == 2 and b"ho?" in r.stdout
    read, write = os.pipe()
    os.close(read)
    try:
        assert subprocess.run(cmd, env=env, stdout=write, stderr=subprocess.PIPE).returncode == 2
    finally:
        os.close(write)


@pytest.mark.parametrize("code,at_once", [(0, False), (2, False), (3, True), (130, True)])
def test_threads_that_wait_for_the_node_do_not_delay_the_exit(monkeypatch, code, at_once):
    left = []
    monkeypatch.setattr(cli, "main", lambda: code)
    monkeypatch.setattr(cli.os, "_exit", left.append)
    with pytest.raises(SystemExit) as ex:
        cli.run()
    assert ex.value.code == code and left == [code] * at_once
