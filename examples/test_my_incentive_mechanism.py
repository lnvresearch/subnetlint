"""Sample: unit-test a subnet's incentive mechanism with no chain and no TAO.

Run with:  pytest examples/test_my_incentive_mechanism.py
The subnetlint pytest plugin provides the fixtures used below.
"""
import numpy as np

from subnetlint.testing import assert_healthy


def my_validator_scores(latencies):
    """Stand-in for your subnet's scoring function: faster miners score higher."""
    s = 1.0 / np.asarray(latencies, dtype=float)
    return s / s.sum()


def test_honest_validators_reach_consensus(make_subnet, run_yuma, lint_subnet):
    m = make_subnet(n=48, validators=6, seed=7)
    miners = m.miners()
    rng = np.random.default_rng(1)
    latencies = rng.uniform(0.1, 1.0, len(miners))
    for v in m.validators():                       # every validator runs your scoring code
        m.weights[v] = 0
        m.weights[v, miners] = my_validator_scores(latencies * rng.uniform(0.9, 1.1, len(miners)))
    res = run_yuma(m.weights, m.stake, m.validator_permit)
    best = miners[np.argmin(latencies)]
    assert res.incentive[best] == res.incentive.max()      # the fastest miner wins
    assert res.validator_trust[m.validators()].min() > 0.8
    assert_healthy(lint_subnet(m), "medium", ignore=["SL101", "SL301"])


def test_a_single_outlier_validator_cannot_hijack_rewards(make_subnet, run_yuma):
    m = make_subnet(n=48, validators=6, seed=7)
    cheater = m.validators()[-1]
    m.weights[cheater] = 0
    m.weights[cheater, m.miners()[-1]] = 1.0       # puts everything on one friend
    res = run_yuma(m.weights, m.stake, m.validator_permit)
    assert res.incentive[m.miners()[-1]] < 0.2
    assert res.validator_trust[cheater] < 0.2


def test_weight_copier_is_caught(make_subnet_series, lint_subnet):
    prev, cur = make_subnet_series(scenarios=["copier"], epochs=2, seed=3)
    codes = {f.code for f in lint_subnet(cur, prev).findings}
    assert "SL302" in codes


def test_live_subnet_snapshot_stays_healthy(chain_snapshot, lint_subnet):
    # pytest --subnetlint-snapshot=snap.json.gz   (skipped otherwise)
    assert_healthy(lint_subnet(chain_snapshot), "high")
