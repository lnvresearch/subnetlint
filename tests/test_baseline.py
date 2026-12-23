import json

import numpy as np
import pytest

from subnetlint import lint
from subnetlint.cli import main
from subnetlint.lint import load_baseline
from subnetlint.model import save_snapshot
from subnetlint.sim import synthetic


@pytest.fixture
def scan(tmp_path, capsys):
    def run(m, *args):
        p = str(tmp_path / "s.json.gz")
        save_snapshot(m, p)
        rc = main(["scan", "--snapshot", p] + list(args))
        return rc, capsys.readouterr()
    return run


def test_accepted_findings_do_not_fail_the_job(scan, tmp_path):
    base = str(tmp_path / "base.json")
    m = synthetic(scenarios=["whale"])
    assert scan(m, "--format", "json", "-o", base)[0] == 0
    assert scan(m, "--fail-on", "high")[0] == 2
    rc, out = scan(m, "--fail-on", "high", "--baseline", base)
    assert rc == 0 and "0 new or worse than the baseline" in out.out


def test_new_and_worse_findings_fail_and_are_marked(scan, tmp_path):
    base = str(tmp_path / "base.json")
    scan(synthetic(scenarios=["whale"]), "--format", "json", "-o", base)
    rc, out = scan(synthetic(scenarios=["whale", "clones"]), "--fail-on", "medium", "--baseline", base)
    assert rc == 2 and any(x.startswith("+") and "SL301" in x for x in out.out.splitlines())
    known = [dict(f, severity="low") for f in load_baseline(base) if f["code"] == "SL101"]
    rep = lint(synthetic(scenarios=["whale"]), baseline=known)
    assert "SL101" in {f.code for f in rep.new_findings()}


def test_another_group_of_validators_is_a_new_finding():
    m = synthetic(scenarios=["clones"], seed=2)
    f = next(f for f in lint(m).to_dict()["findings"] if f["code"] == "SL301")
    assert "SL301" not in {x.code for x in lint(m, baseline=[f]).new_findings()}
    other = dict(f, hotkeys=["5Other"])
    assert "SL301" in {x.code for x in lint(m, baseline=[other]).new_findings()}


def test_resolved_findings_are_listed(scan, tmp_path):
    base = str(tmp_path / "base.json")
    scan(synthetic(scenarios=["no_commit_reveal"]), "--format", "json", "-o", base)
    assert "resolved: SL501" in scan(synthetic(), "--baseline", base)[1].out


def test_ignore(scan):
    m = synthetic(scenarios=["whale"])
    assert "SL101" not in scan(m, "--ignore", "sl101")[1].out
    assert scan(m, "--ignore", "SL999")[0] == 1


def test_bad_baseline_is_an_error_not_a_pass(scan, tmp_path):
    p = tmp_path / "b.json"
    for text in ("", "{}", '{"findings": [{"code": "SL101"}]}', "[]"):
        p.write_text(text)
        assert scan(synthetic(), "--fail-on", "high", "--baseline", str(p))[0] == 1
    assert scan(synthetic(), "--baseline", str(tmp_path / "missing.json"))[0] == 1


def test_a_share_that_grew_is_worse(scan, tmp_path):
    base = str(tmp_path / "base.json")
    m = synthetic(scenarios=["whale"])
    scan(m, "--format", "json", "-o", base)
    old = lint(m).metrics["validator_stake_top1"]
    top, rest = int(np.argmax(m.stake)), float(np.sort(m.stake[m.validators()])[:-1].sum())

    def holds(share):
        m.stake[top] = rest * share / (1 - share)
        return scan(m, "--fail-on", "high", "--ignore", "SL103,SL204,SL601", "--baseline", base)[0]

    assert holds(old + 0.05) == 0 and holds(old + 0.12) == 2


def test_another_validator_in_charge_is_a_new_finding():
    m = synthetic(scenarios=["whale"])
    base = lint(m).to_dict()["findings"]
    a, b = int(np.argmax(m.stake)), int(m.validators()[-1])
    assert "SL101" not in {f.code for f in lint(m, baseline=base).new_findings()}
    m.stake[[a, b]] = m.stake[[b, a]]
    assert "SL101" in {f.code for f in lint(m, baseline=base).new_findings()}


def test_a_baseline_of_another_subnet_is_refused(scan, tmp_path):
    base = str(tmp_path / "base.json")
    m = synthetic()
    scan(m, "--format", "json", "-o", base)
    m.netuid += 1
    rc, out = scan(m, "--baseline", base)
    assert rc == 1 and "is a report of subnet" in out.err


def test_fail_on_none_only_reports(scan):
    assert scan(synthetic(scenarios=["whale"]), "--fail-on", "none")[0] == 0


def silent(*who):
    m = synthetic(seed=2)
    v = m.validators()[np.argsort(-m.stake[m.validators()])]
    m.owner_uids, m.last_update[:] = [], m.block - 10
    m.last_update[v[list(who)]] = m.block - m.params.activity_cutoff - 5
    return m


def test_another_silent_validator_is_worse_and_one_less_is_not():
    def new(m, base):
        return "SL201" in {f.code for f in lint(m, baseline=lint(base).to_dict()["findings"]).new_findings()}

    assert not new(silent(1), silent(1)) and new(silent(2), silent(1))
    assert new(silent(1, 4), silent(1)) and not new(silent(4), silent(1, 4))


def test_ignored_rules_are_not_called_resolved(scan, tmp_path):
    base = str(tmp_path / "base.json")
    m = synthetic(scenarios=["whale"])
    scan(m, "--format", "json", "-o", base)
    assert "resolved" not in scan(m, "--baseline", base, "--ignore", "SL101")[1].out


@pytest.mark.parametrize("part,severity", [(0.005, "low"), (0.15, "medium"), (0.3, "high")])
def test_severity_of_silent_validators_is_the_documented_one(part, severity):
    m = silent(1)
    v = m.validators()
    who = v[np.argsort(-m.stake[v])][1]
    rest = m.stake[v].sum() - m.stake[who]
    m.stake[who] = rest * part / (1 - part)
    assert next(f for f in lint(m).findings if f.code == "SL201").severity == severity
