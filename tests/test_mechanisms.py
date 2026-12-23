"""Subnets that split their emission over several incentive mechanisms."""
import os
from dataclasses import replace

import numpy as np
import pytest

from subnetlint import lint
from subnetlint import chain as C
from subnetlint.forecast import forecast, render_forecast
from subnetlint.lint import load_baseline
from subnetlint.model import Mechanism, load_snapshot, save_snapshot
from subnetlint.sim import run_epoch, synthetic
from subnetlint.sim.epoch import U16, blend, run_epochs
from fake_chain import FakeClient, build_storage, vec

HERE = os.path.join(os.path.dirname(__file__), "fixtures")


def two(split=(0.0, 1.0), first=("stale",), second=("healthy",), seed=1):
    """A subnet whose mechanism 0 and 1 come from two synthetic subnets with the same stake."""
    a, b = synthetic(seed=seed, scenarios=first), synthetic(seed=seed, scenarios=second)
    a.mechanisms = [Mechanism(x.weights, x.last_update, x.incentive, x.consensus, x.bonds) for x in (a, b)]
    a.mechanism_split, a.params = list(split), replace(a.params, mechanisms=2)
    a.owner_uids = []
    return a, b


def codes(rep):
    return {f.code for f in rep.findings}


def test_a_mechanism_without_emission_is_not_judged():
    m, _ = two((0.0, 1.0))
    assert "SL201" not in codes(lint(m))
    m, _ = two((1.0, 0.0))
    f = next(f for f in lint(m).findings if f.code == "SL201")
    assert f.message.startswith("Mechanism 0: ") and f.data["mechanism"] == 0


def test_earned_adds_up_by_the_split():
    m, b = two((0.25, 0.75))
    assert np.allclose(m.earned(), 0.25 * m.incentive + 0.75 * b.incentive)
    assert m.mechanism(1).earned() is m.mechanism(1).incentive
    assert m.paying() == [0, 1] and two((0.0, 1.0))[0].paying() == [1]
    single = synthetic()
    assert single.mechanism(0) is single and single.paying() == [0]
    with pytest.raises(IndexError):
        single.mechanism(1)


def test_the_same_problem_in_two_mechanisms_costs_points_once():
    one, _ = two((1.0, 0.0), first=("stale",), second=("stale",))
    both, _ = two((0.5, 0.5), first=("stale",), second=("stale",))
    assert sum(f.code == "SL201" for f in lint(both).findings) == 2
    assert lint(both).score == lint(one).score


def test_baseline_knows_which_mechanism(tmp_path):
    import json
    m, _ = two((1.0, 0.0), second=("stale",))
    p = str(tmp_path / "b.json")
    with open(p, "w") as fh:
        json.dump(lint(m).to_dict(), fh)
    m.mechanism_split = [0.5, 0.5]
    fresh = lint(m, baseline=load_baseline(p)).new_findings()
    assert [f.data["mechanism"] for f in fresh if f.code == "SL201"] == [1]


def test_snapshot_keeps_every_mechanism(tmp_path):
    m, b = two((0.25, 0.75))
    p = str(tmp_path / "s.json.gz")
    save_snapshot(m, p)
    g = load_snapshot(p)
    assert g.mechanism_split == [0.25, 0.75] and len(g.mechanisms) == 2
    assert np.allclose(g.mechanisms[1].weights, b.weights, atol=1e-7) and (g.mechanisms[1].bonds == b.bonds).all()
    assert g.mechanisms[0].weights is g.weights
    assert lint(g).to_dict() == lint(m).to_dict()


def test_a_mechanism_list_must_fit():
    m, _ = two()
    m.mechanism_split = [1.0]
    with pytest.raises(ValueError, match="mechanism"):
        lint(m)


def test_blend_weights_and_rounds_down():
    m = synthetic(seed=1)
    r = run_epoch(m)
    mixed = blend([r, r], [0.2, 0.8])
    for name in ("dividends", "validator_trust", "consensus"):
        diff = np.floor(getattr(r, name) * U16 + 1e-6) - np.round(getattr(mixed, name) * U16)
        assert diff.min() >= 0 and diff.max() <= 2
    assert np.allclose(mixed.incentive, r.incentive)


def test_the_epoch_follows_the_mechanism_that_pays():
    m, b = two((0.0, 1.0))
    r = run_epoch(m)
    assert np.allclose(r.incentive, run_epoch(b).incentive)
    assert len(run_epochs(m, 3).mechanisms) == 2


def test_new_weights_go_to_the_mechanism_that_pays():
    m, _ = two((0.0, 1.0))
    uid, miner = int(m.validators()[0]), int(m.miners()[-1])
    fc = forecast(m, uid=uid, weights={miner: 1.0})
    assert "in mechanism 1" in fc.changes[0]
    assert fc.new.validator_trust[uid] < fc.base.validator_trust[uid]
    assert "effect on uid %d: trust" % uid in render_forecast(fc)
    idle = forecast(m, uid=uid, weights={miner: 1.0}, mechanism=0)
    assert any("gets no emission" in n for n in idle.notes)
    assert np.allclose(idle.new.dividends, idle.base.dividends)


def test_with_two_paying_mechanisms_the_user_has_to_choose():
    m, _ = two((0.4, 0.6), first=("healthy",))
    uid = int(m.validators()[0])
    with pytest.raises(ValueError, match=r"0 \(40% of emission\), 1 \(60% of emission\).*--mechanism"):
        forecast(m, uid=uid, weights={20: 1.0})
    a = forecast(m, uid=uid, weights={20: 1.0}, mechanism=0).new
    b = forecast(m, uid=uid, weights={20: 1.0}, mechanism=1).new
    assert a.mechanisms[0].validator_trust[uid] < 0.9 < a.mechanisms[1].validator_trust[uid] + 0.5
    assert not np.allclose(a.validator_trust, b.validator_trust)
    with pytest.raises(ValueError, match="no mechanism 2"):
        forecast(m, uid=uid, weights={20: 1.0}, mechanism=2)


def test_the_reader_finds_every_mechanism():
    m, b = synthetic(n=40, validators=6, seed=3), synthetic(n=40, validators=6, seed=4)
    pubs = [bytes([i + 1]) * 32 for i in range(m.n)]
    st = build_storage(m, pubs)
    plain = C.fetch_metagraph(m.netuid, client=FakeClient(dict(st), block=m.block))
    assert plain.mechanisms == [] and plain.mechanism_split == []
    st[C.netuid_key("MechanismCountCurrent", m.netuid)] = b"\x02"
    idx = C.u16(m.netuid + 4096)
    st[C.prefix("LastUpdate") + idx] = vec(b.last_update, "<Q")
    st[C.prefix("Incentive") + idx] = vec(np.round(b.incentive * C.U16), "<H")
    other = build_storage(replace(b, netuid=m.netuid), pubs)
    for i in range(m.n):
        k = C.prefix("Weights") + C.u16(m.netuid) + C.u16(i)
        if k in other:
            st[C.prefix("Weights") + idx + C.u16(i)] = other[k]
    got = C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block))
    assert got.mechanism_split == [0.5, 0.5]                       # never set: even
    assert np.allclose(got.mechanisms[1].weights, b.weights, atol=1e-3)
    assert (got.mechanisms[1].last_update == b.last_update).all()
    assert np.allclose(got.weights, plain.weights)
    st[C.netuid_key("MechanismEmissionSplit", m.netuid)] = vec([13107, 52428], "<H")
    got = C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block))
    assert np.allclose(got.mechanism_split, [0.2, 0.8])


def test_recorded_subnet_whose_first_mechanism_is_retired():
    """Subnet 44 pays through mechanism 1 only. Looking at mechanism 0 said that nobody votes and all incentive is burned."""
    m = load_snapshot(os.path.join(HERE, "epoch-sn44.json.gz"))
    assert m.mechanism_split == [0.0, 1.0] and m.paying() == [1]
    assert m.incentive[m.owner_uids].sum() > 0.99 and m.earned()[m.owner_uids].sum() == 0
    f = {f.code: f for f in lint(m).findings}
    assert "SL104" not in f and f["SL201"].severity != "high"
    assert "3 of 242 miners earn" in f["SL102"].message


def test_metrics_keep_their_plain_names():
    """The worst mechanism under the name that subnets with one mechanism use, each one under its own."""
    from subnetlint.report import render_html
    m = load_snapshot(os.path.join(HERE, "epoch-sn107.json.gz"))
    rep = lint(m)
    each = [v for k, v in rep.metrics.items() if k.startswith("mechanism_") and k.endswith("max_pairwise_cosine")]
    assert each and rep.metrics["max_pairwise_cosine"] == max(each) > 0.9
    assert {"copy_clusters", "stale_stake_share", "validators_stale"} <= set(rep.metrics)
    assert ">0.000<" not in render_html(rep).split("Max validator weight similarity")[1][:80]
