"""Forecasts against what the chain recorded later, and the assumption that makes them work: everybody's scores move."""
import json
import os
from dataclasses import replace

import numpy as np
import pytest

from subnetlint import backtest as B
from subnetlint import chain as C
from subnetlint.cli import main
from subnetlint.forecast import forecast, move_market
from subnetlint.model import load_snapshot
from subnetlint.sim import synthetic
from subnetlint.sim.epoch import step

HERE = os.path.join(os.path.dirname(__file__), "fixtures")


def row(m, u):
    return {int(j): float(m.weights[u, j]) for j in np.flatnonzero(m.weights[u])}


def agreed(seed=1):
    """Everybody votes the same, then the scores of all miners change."""
    m = synthetic(seed=seed)
    v, mi = m.validators(), m.miners()
    m.weights[v] = m.weights[v[0]]
    new = np.zeros(m.n)
    new[mi] = np.random.default_rng(seed).random(len(mi)) ** 4
    return m, {int(u): float(new[u]) for u in mi if new[u] > 0}


def test_a_good_update_in_a_moving_market_is_not_a_loss_of_trust():
    m, new = agreed()
    uid = int(m.validators()[-1])
    old_way = forecast(m, uid=uid, weights=new)
    assert old_way.new.validator_trust[uid] < 0.7 and any("--current" in n for n in old_way.notes)
    fc = forecast(m, uid=uid, weights=new, current=new)
    assert fc.new.validator_trust[uid] == pytest.approx(1.0, abs=1e-3)
    assert fc.base.validator_trust[uid] == pytest.approx(1.0, abs=1e-3)
    assert not any("--current" in n for n in fc.notes) and "instead of what its current code" in fc.changes[0]


def test_standing_still_in_a_moving_market_is():
    m, new = agreed()
    uid = int(m.validators()[-1])
    assert forecast(m, uid=uid, weights=row(m, uid)).new.validator_trust[uid] > 0.99
    assert forecast(m, uid=uid, weights=row(m, uid), current=new).new.validator_trust[uid] < 0.7


def test_disagreement_survives_the_move():
    m, new = agreed()
    v = m.validators()
    other, uid = int(v[1]), int(v[-1])
    fav = int(m.miners()[0])
    m.weights[other] *= 0.8
    m.weights[other, fav] += 0.2
    moved, notes = move_market(m, uid, new)
    gap = np.abs(m.weights[other] - m.weights[uid]).sum()
    assert notes == [] and np.allclose(moved.weights[v].sum(1), 1)
    assert np.abs(moved.weights[other] - moved.weights[uid]).sum() == pytest.approx(gap, rel=0.3)


def test_silent_validators_do_not_move_and_a_newcomer_cannot_tell():
    m, new = agreed()
    v = m.validators()
    m.last_update[v[1]] = m.block - m.params.activity_cutoff - 1
    moved, _ = move_market(m, int(v[-1]), new)
    assert (moved.weights[v[1]] == m.weights[v[1]]).all() and moved.last_update[v[1]] == m.last_update[v[1]]
    m.weights[v[-1]] = 0
    same, notes = move_market(m, int(v[-1]), new)
    assert same is m and "unknown" in notes[0]


def test_current_needs_weights():
    m, new = agreed()
    with pytest.raises(ValueError, match="compared with"):
        forecast(m, uid=1, current=new)


def test_cli_current(tmp_path, capsys):
    from subnetlint.model import save_snapshot
    m, new = agreed()
    uid = str(int(m.validators()[-1]))
    s, w = str(tmp_path / "s.json.gz"), str(tmp_path / "w.json")
    save_snapshot(m, s)
    with open(w, "w") as fh:
        json.dump(new, fh)
    args = ["forecast", "--snapshot", s, "--uid", uid, "--min-vtrust", "0.9"]
    assert main(args + ["--weights", w]) == 2
    assert main(args + ["--weights", w, "--current", w]) == 0
    assert main(args + ["--current", w]) == 1


def test_a_fall_that_happened():
    """Subnet 101, epoch at block 9752046: uid 60 changed its weights and its trust fell from 0.952 to 0.099."""
    before, after = (load_snapshot(os.path.join(HERE, "backtest-sn101-%s.json.gz" % x)) for x in ("before", "after"))
    rows = B.compare(before, after, hidden=1)
    t = {r["uid"]: r["validator_trust"] for r in rows}
    assert t[60]["before"] == pytest.approx(0.952, abs=1e-3) and t[60]["actual"] == pytest.approx(0.099, abs=1e-3)
    assert len(rows) == 9 and all(abs(x["forecast"] - x["actual"]) < 0.002 for x in t.values())
    assert all(before.validator_trust[r["reference_uid"]] >= 0.9 for r in rows)


def test_backtest_reads_the_epochs_it_needs(monkeypatch, capsys):
    """A chain of synthetic epochs: every state is what the epoch model made of the one before."""
    m, new = agreed(3)
    m.params = replace(m.params, commit_reveal=False)
    m.last_epoch = m.block
    epochs, uids = [m], m.validators()
    for k in range(3):
        n = replace(epochs[-1], weights=epochs[-1].weights.copy(), last_update=epochs[-1].last_update.copy())
        rng = np.random.default_rng(k)
        n.weights[uids] = n.weights[uids[0]] * rng.uniform(0.5, 1.5, n.n)
        n.weights[uids] /= n.weights[uids].sum(1, keepdims=True)
        n.last_update[uids] = n.block + 10
        after, r = step(n)
        after.incentive, after.dividends, after.validator_trust, after.last_update = r.incentive, r.dividends, r.validator_trust, n.last_update
        epochs.append(after)
    at = {e.block: e for e in epochs}

    monkeypatch.setattr(B, "pinned", lambda c, block=None: (c, block or epochs[-1].block + 5, block or epochs[-1].block + 5))
    monkeypatch.setattr(B, "fetch_metagraph", lambda netuid, client, at: {e.block: e for e in epochs}[at])

    class Chain:
        network = "finney"

        def one(self, key, block):
            if key == C.netuid_key("LastEpochBlock", 7):
                return C.struct.pack("<Q", max(b for b in at if b <= block))
            if key == C.netuid_key("CommitRevealWeightsEnabled", 7):
                return b"\x00"

    d = B.backtest(7, epochs=2, client=Chain())
    assert d["epochs_ahead"] == 1 and d["epoch_blocks"] == sorted(at)[:1:-1]
    assert d["trust_within_0.05"]["forecast"] == d["trust_within_0.05"]["of"] == 2 * len(uids)
    text = B.render_backtest(d)
    assert "within 0.05 of the forecast on 16 of 16" in text and "1 epoch earlier" in text
    assert "Nothing to compare" in B.render_backtest(dict(d, updates=[]))
    with pytest.raises(ValueError):
        B.backtest(7, epochs=0)
