import numpy as np
import pytest

from subnetlint import Config, lint
from subnetlint.findings import RULES
from subnetlint.sim import SCENARIOS, synthetic, synthetic_series
from subnetlint.testing import assert_healthy


def codes(rep):
    return {f.code for f in rep.findings}


@pytest.mark.parametrize("seed", range(6))
def test_healthy_subnet_is_clean(seed):
    rep = lint(synthetic(seed=seed))
    assert not rep.has_at_least("high")
    assert rep.score >= 85
    assert_healthy(rep, "medium", ignore=["SL101"])  # tiny validator sets can be lumpy


@pytest.mark.parametrize("scenario,code", [
    ("whale", "SL101"), ("whale", "SL103"), ("stale", "SL201"), ("dead_miners", "SL401"),
    ("sybil", "SL404"), ("uniform", "SL206"), ("no_commit_reveal", "SL501"),
])
def test_scenario_triggers_rule(scenario, code):
    assert code in codes(lint(synthetic(scenarios=[scenario], seed=1)))


def test_clones_detected_in_single_snapshot():
    rep = lint(synthetic(scenarios=["clones"], seed=2))
    f = [x for x in rep.findings if x.code == "SL301"]
    assert f and {0, 1, 2} <= set(f[0].uids)


@pytest.mark.parametrize("seed", range(4))
def test_lagged_copy_needs_previous_snapshot(seed):
    prev, cur = synthetic_series(scenarios=["copier"], epochs=2, seed=seed)
    assert "SL302" not in codes(lint(cur))
    f = [x for x in lint(cur, prev).findings if x.code == "SL302"]
    assert f and f[0].uids == [7, 0]


def test_no_false_lag_when_nobody_copies():
    for seed in range(4):
        prev, cur = synthetic_series(scenarios=["healthy"], epochs=2, seed=seed)
        assert "SL302" not in codes(lint(cur, prev))


def test_config_threshold_changes_outcome():
    m = synthetic(scenarios=["clones"], seed=2)
    assert "SL301" in codes(lint(m))
    assert "SL301" not in codes(lint(m, config=Config(copy_cosine=1.01)))


def test_every_rule_has_docs():
    for r in RULES.values():
        assert r.title and r.why and r.fix


def test_all_scenarios_run():
    for s in SCENARIOS:
        rep = lint(synthetic(scenarios=[s]))
        assert 0 <= rep.score <= 100


def test_assert_healthy_raises_with_message():
    rep = lint(synthetic(scenarios=["whale"]))
    with pytest.raises(AssertionError, match="SL101"):
        assert_healthy(rep, "low")


def test_no_validators_is_reported():
    m = synthetic()
    m.validator_permit[:] = False
    assert "SL701" in codes(lint(m))


def test_unknown_scenario_rejected():
    with pytest.raises(ValueError):
        synthetic(scenarios=["nope"])


def test_metrics_doc_covers_every_rule():
    import os
    doc = open(os.path.join(os.path.dirname(__file__), "..", "docs", "METRICS.md")).read()
    for code in RULES:
        assert "## " + code in doc
