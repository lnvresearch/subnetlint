"""The chain gives a validator permit to the uids with the most stake. Whether they validate is another question."""
import numpy as np

from subnetlint import lint
from subnetlint.report.text import miner_rows
from subnetlint.sim import synthetic


def with_permits():
    """Uid 30 is the top miner and uid 31 an idle uid; both have enough stake for a permit and never set weights."""
    m = synthetic(seed=1)
    m.owner_uids = [40]
    m.validator_permit[[30, 31]] = True
    m.stake[[30, 31]] = 0.5 * m.stake[m.validators()].max()
    m.last_update[[30, 31]] = m.registered_at[[30, 31]] = m.block - 60000
    m.incentive[30], m.incentive[31] = 1.0, 0.0
    m.incentive /= m.incentive.sum()
    return m


def found(m):
    return {f.code: f for f in lint(m).findings}


def test_a_permit_holder_that_earns_and_never_voted_is_a_miner():
    m = with_permits()
    assert 30 in m.miners() and 30 not in m.raters() and 30 in m.validators()
    f = found(m)
    assert 30 in f["SL102"].uids and miner_rows(m)[0]["uid"] == 30
    assert "SL104" not in f                           # its income is not "kept by validators"
    assert "SL201" not in f and f["SL203"].uids == [31]


def test_a_validator_that_voted_once_and_stopped_is_stale():
    m = with_permits()
    m.last_update[31] += 100
    m.weights[31] = m.weights[0]
    f = found(m)
    assert f["SL201"].uids == [31] and "SL203" not in f


def test_the_owners_idle_uid_is_not_a_silent_validator():
    m = with_permits()
    m.validator_permit[40] = True
    m.last_update[40] = m.registered_at[40] = 0
    m.weights[40] = 0
    assert 40 not in m.raters()
    assert found(m)["SL203"].uids == [31]


def test_snapshots_without_owner_data_keep_the_old_roles():
    m = with_permits()
    m.owner_uids = None
    assert 30 not in m.miners() and (m.raters() == m.validators()).all()
    assert {30, 31} <= set(found(m)["SL201"].uids)


def test_never_voted_needs_both_no_update_and_no_weights():
    m = with_permits()
    assert m.never_voted()[[30, 31]].all()
    m.weights[30, 5] = 1.0
    assert not m.never_voted()[30]
    assert np.flatnonzero(m.never_voted() & m.validator_permit).tolist() == [31]
