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


def test_burned_incentive_is_told_apart_from_validator_income():
    m = synthetic(seed=1)
    m.owner_uid, m.owner_uids = 20, [20]
    m.incentive = m.incentive * 0.3
    m.incentive[20], m.incentive[2] = 0.6, 0.1
    f = next(f for f in lint(m).findings if f.code == "SL104")
    assert f.severity == "medium" and f.uids == [20, 2]
    assert "60% of miner incentive goes to the subnet owner's hotkeys" in f.message and "10% goes to other validators" in f.message
    assert "SL102" not in codes(lint(m))            # the owner is not the "top miner"


def test_a_vote_to_burn_is_not_a_lazy_validator():
    m = synthetic(seed=1)
    m.weights[3] = 0
    m.weights[3, 20] = 1.0
    assert "SL206" in codes(lint(m))
    m.owner_uids = [20]
    assert "SL206" not in codes(lint(m))


def test_null_consensus_is_judged_by_its_deciding_validator():
    m = synthetic(seed=1, scenarios=["whale", "clones"])
    m.params.consensus_mode = "null"
    assert "SL105" in codes(lint(m)) and not codes(lint(m)) & {"SL101", "SL103", "SL201", "SL301"}
    m.last_update[0] = m.block - m.params.activity_cutoff - 1
    assert any(f.code == "SL201" and f.uids == [0] for f in lint(m).findings)
    m.weights[0] = 0
    assert any(f.code == "SL203" and f.severity == "high" for f in lint(m).findings)


def test_inactive_miners_are_normal():
    m = synthetic(seed=1)
    m.active[m.miners()] = False
    assert "SL403" not in codes(lint(m))


def test_several_mechanisms_are_announced():
    m = synthetic(seed=1)
    m.params.mechanisms = 2
    assert "SL702" in codes(lint(m))
