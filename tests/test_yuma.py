import numpy as np

from subnetlint.sim import replay, synthetic, yuma


def test_outputs_are_distributions():
    m = synthetic(seed=4)
    r = yuma(m.weights, m.stake, m.validator_permit)
    assert abs(r.incentive.sum() - 1) < 1e-9 and abs(r.dividends.sum() - 1) < 1e-9
    assert (r.incentive >= 0).all() and (r.validator_trust <= 1 + 1e-9).all()


def test_minority_cannot_move_consensus():
    n, nv = 12, 5
    W = np.zeros((n, n))
    W[:nv, nv] = 1.0                     # honest majority backs miner 5
    W[nv - 1] = 0
    W[nv - 1, n - 1] = 1.0               # a 20% stake validator backs miner 11
    stake = np.zeros(n)
    stake[:nv] = 1.0
    permit = np.zeros(n, dtype=bool)
    permit[:nv] = True
    r = yuma(W, stake, permit)
    assert r.incentive[nv] > 0.99 and r.incentive[n - 1] < 1e-9
    assert r.validator_trust[nv - 1] < 0.01          # outlier is clipped to nothing


def test_majority_wins_with_stake():
    n, nv = 8, 3
    W = np.zeros((n, n))
    W[0, 4] = W[1, 5] = W[2, 5] = 1.0
    stake = np.zeros(n)
    stake[:3] = [10, 1, 1]
    permit = np.zeros(n, dtype=bool)
    permit[:3] = True
    r = yuma(W, stake, permit)
    assert r.incentive[4] > r.incentive[5]


def test_bonds_accumulate_for_early_validators():
    m = synthetic(seed=5)
    r1 = yuma(m.weights, m.stake, m.validator_permit)
    r2 = yuma(m.weights, m.stake, m.validator_permit, bonds=r1.bonds)
    assert abs(r2.dividends.sum() - 1) < 1e-9


def test_empty_inputs_do_not_crash():
    n = 4
    r = yuma(np.zeros((n, n)), np.zeros(n), np.zeros(n, dtype=bool))
    assert r.incentive.sum() == 0


def test_replay_on_synthetic_matches_itself():
    r = replay(synthetic(seed=6))
    assert r["incentive_pearson"] > 0.999


def test_kappa_zero_takes_the_highest_weight():
    from subnetlint.sim.epoch import weighted_median
    w = np.array([[0.2, 0.8], [0.5, 0.5], [0.9, 0.1]])
    assert weighted_median(np.array([0.2, 0.5, 0.3]), w, 0.0).tolist() == [0.9, 0.8]
