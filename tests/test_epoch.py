"""The epoch model against epochs the chain really ran.

Each ``epoch-sn*.json.gz`` holds a subnet one block before an epoch and, under ``after``, the values the chain stored.
"""
import glob
import gzip
import json
import os

import numpy as np
import pytest

from subnetlint.model import Metagraph, load_snapshot
from subnetlint.sim import CannotSimulate, run_epoch, synthetic
from subnetlint.sim.epoch import U16, next_epoch_block, run_epochs, weighted_median

HERE = os.path.join(os.path.dirname(__file__), "fixtures")
EPOCHS = sorted(glob.glob(os.path.join(HERE, "epoch-sn*.json.gz")))


def load_epoch(path):
    with gzip.open(path) as fh:
        d = json.load(fh)
    return Metagraph.from_dict(d), d["after"]


def test_epoch_fixtures_cover_every_consensus_variant():
    seen = {(m.params.consensus_mode, m.params.yuma3, m.params.liquid_alpha) for m, _ in map(load_epoch, EPOCHS)}
    assert {("yuma", False, False), ("yuma", True, False), ("yuma", True, True)} <= seen
    assert "null" in {s[0] for s in seen}


@pytest.mark.parametrize("path", EPOCHS, ids=[os.path.basename(p) for p in EPOCHS])
def test_epoch_matches_what_the_chain_stored(path):
    m, after = load_epoch(path)
    r = run_epoch(m, after["block"])
    for name, tol in ((("incentive", 1),) if not r.mechanisms else ()) + ( ("consensus", 1), ("validator_trust", 1), ("dividends", 2)):
        diff = np.abs(np.floor(getattr(r, name) * U16 + 1e-6) - np.array(after[name]))
        assert diff.max() <= tol, "%s: uid %d is off by %d/65535" % (name, diff.argmax(), diff.max())
    assert len(after.get("mechanism_incentive", [])) == len(r.mechanisms)
    for part, stored in zip(r.mechanisms, after.get("mechanism_incentive", [])):
        assert np.abs(np.floor(part.incentive * U16 + 1e-6) - np.array(stored)).max() <= 1


def test_a_scheduled_epoch_comes_first():
    m = synthetic(seed=3)
    due = next_epoch_block(m)
    m.pending_epoch = due - 5
    assert next_epoch_block(m) == due - 5
    m.pending_epoch = due + 50
    assert next_epoch_block(m) == due


def test_weighted_median_needs_kappa_of_the_stake():
    w = np.array([[0.9], [0.5], [0.1]])
    assert weighted_median(np.array([0.2, 0.4, 0.4]), w, 0.5)[0] == 0.5
    assert weighted_median(np.array([0.6, 0.2, 0.2]), w, 0.5)[0] == 0.9
    assert weighted_median(np.array([0.6, 0.2, 0.2]), w, 0.7)[0] == 0.5


def test_validators_past_the_activity_cutoff_do_not_vote():
    m = synthetic(seed=3)
    m.last_update[0] = next_epoch_block(m) - m.params.activity_cutoff - 1
    r = run_epoch(m)
    assert r.active_stake[0] == 0 and r.active_stake[1] > 0
    m.last_update[0] += 1
    assert run_epoch(m).active_stake[0] > 0


def test_weights_older_than_the_target_registration_are_dropped():
    m = synthetic(seed=3)
    miner = int(np.argmax(m.incentive))
    assert run_epoch(m).incentive[miner] > 0
    m.registered_at[miner] = m.block
    assert run_epoch(m).incentive[miner] == 0


def test_self_weight_counts_only_for_the_owner():
    m = synthetic(seed=3)
    m.weights[0] = 0
    m.weights[0, 0] = 1.0
    assert run_epoch(m).validator_trust[0] == 0
    m.weights[: m.params.max_allowed_uids] = 0
    m.weights[m.validators(), 0] = 1.0
    m.owner_uid = 0
    assert run_epoch(m).incentive[0] == pytest.approx(1.0)


def test_stake_threshold():
    m = synthetic(seed=3)
    m.params.stake_threshold = float(np.sort(m.stake[m.validators()])[1])
    assert (run_epoch(m).active_stake > 0).sum() == len(m.validators()) - 1


def test_null_consensus_follows_one_validator_and_pays_dividends_by_stake():
    m = synthetic(seed=3)
    m.params.consensus_mode = "null"
    r, top = run_epoch(m), int(np.argmax(m.stake))
    assert np.allclose(r.incentive, m.weights[top])
    assert np.allclose(r.dividends, m.stake / m.stake.sum())


def test_bonds_settle_when_nothing_changes():
    m = synthetic(seed=3)
    a, b = run_epochs(m, 80).dividends, run_epochs(m, 90).dividends
    assert np.abs(a - b).max() < 1e-3
    with pytest.raises(ValueError):
        run_epochs(m, 0)


def test_old_snapshots_and_unknown_modes_are_refused():
    with pytest.raises(CannotSimulate, match="recorded before 0.3.0"):
        run_epoch(load_snapshot(os.path.join(HERE, "sn1.json.gz")))
    m = synthetic()
    m.params.consensus_mode = "unknown"
    with pytest.raises(CannotSimulate, match="too old"):
        run_epoch(m)


class _Node:
    """Answers the few calls replay_live makes itself; the metagraph is served by the patched fetch."""

    def __init__(self, network="finney"):
        self.network = network

    def head(self):
        return "0xhead", 1010

    def one(self, key, at):
        return (1000).to_bytes(8, "little")

    def call(self, method, params):
        return "0x%d" % params[0]


def _serve(monkeypatch, before, after, broken=()):
    from subnetlint import chain

    seen = []

    def fetch(netuid, client, at):
        seen.append((client.network, at))
        if client.network in broken:
            raise chain.RpcError("state discarded")
        return {"0x999": before, "0x1000": after}[at]

    monkeypatch.setattr(chain, "fetch_metagraph", fetch)
    monkeypatch.setattr(chain, "Client", _Node)
    return seen


def _epoch_pair(**params):
    from dataclasses import replace

    from subnetlint.sim import synthetic

    before = synthetic(scenarios=("healthy",))
    before = replace(before, params=replace(before.params, **params))
    r = run_epoch(before, 1000)
    return before, replace(before, **{k: np.floor(getattr(r, k) * U16 + 1e-6) / U16
                                      for k in ("incentive", "consensus", "validator_trust", "dividends")})


def test_replay_live_compares_with_the_chain_and_finds_a_difference(monkeypatch):
    from subnetlint.sim import replay_live

    before, after = _epoch_pair()
    _serve(monkeypatch, before, after)
    assert replay_live(1)["dividends"] == {"max_diff": 0, "uids_off_by_more_than_1": 0}
    after.dividends[0] += 10 / U16
    assert replay_live(1)["dividends"] == {"max_diff": 10, "uids_off_by_more_than_1": 1}


def test_replay_live_skips_values_the_chain_blends_over_mechanisms(monkeypatch):
    from subnetlint.sim import replay_live

    _serve(monkeypatch, *_epoch_pair(mechanisms=2))
    r = replay_live(1)
    assert r["incentive"]["max_diff"] == 0 and "dividends" not in r and "consensus" not in r


def test_replay_live_falls_back_to_an_archive_node(monkeypatch):
    from subnetlint.sim import replay_live

    seen = _serve(monkeypatch, *_epoch_pair(), broken=("finney",))
    assert replay_live(1)["incentive"]["max_diff"] == 0
    assert seen == [("finney", "0x999"), ("archive", "0x999"), ("archive", "0x1000")]


def test_forecast_expects_regular_voters_to_vote_again():
    """With an activity cutoff of one epoch, everybody's last vote is too old at the next epoch unless they vote again."""
    m = synthetic(seed=3)
    m.params.activity_cutoff = m.params.tempo
    m.last_epoch = m.block
    v = m.validators()
    m.last_update[v] = m.block - 50
    assert run_epoch(m).active_stake.sum() == 0                # nobody votes again: what the chain would do
    assert (run_epochs(m, 1).active_stake[v] > 0).all()
    assert (run_epochs(m, 5).active_stake[v] > 0).all()
    m.params.activity_cutoff = 4 * m.params.tempo + 50
    m.last_update[v[0]] = m.block - 4 * m.params.tempo         # silent for more than three epochs: it is about to fall silent
    r = run_epochs(m, 1)
    assert r.active_stake[v[0]] == 0 and (r.active_stake[v[1:]] > 0).all()


def test_validators_that_vote_every_second_epoch_are_not_taken_for_gone():
    """Subnet 12 on 30 December 2026: all had voted 1.9 epochs before, and the forecast for the 20th payout was nothing for anybody."""
    m = synthetic(seed=3)
    m.params.activity_cutoff = 5000
    m.last_epoch = m.block - 10
    v = m.validators()
    m.last_update[v] = m.block - 693
    r = run_epochs(m, 20)
    assert (r.active_stake[v] > 0).all() and r.incentive.sum() > 0.99


def test_a_look_ahead_from_the_middle_of_an_epoch_keeps_regular_voters():
    """Someone who votes once an epoch and has not voted yet in this one is late only on paper."""
    m = synthetic(seed=3)
    m.params.weights_rate_limit = 100
    v = m.validators()
    m.last_epoch = m.block - 200                                    # 200 blocks into an epoch of 360
    m.last_update[v] = m.last_epoch - 5
    m.last_update[v[1]] = m.block - 1
    r = run_epochs(m, 50)
    assert (r.active_stake[v] > 0).all()
