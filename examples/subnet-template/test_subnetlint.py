"""Tests for the official subnet template's own scoring function. Copy this file into the template's tests/ folder.

The scoring function is loaded from its file with a stand-in for ``bittensor``, which it uses only to log, so the SDK is
not needed. In your own subnet, import your scoring function as usual instead.
"""
import importlib.util
import sys
import types
from pathlib import Path

import numpy as np
import pytest

REWARD = Path(__file__).resolve().parents[1] / "template" / "validator" / "reward.py"


@pytest.fixture
def get_rewards(monkeypatch):
    if not REWARD.exists():
        pytest.skip("copy this file into the tests/ folder of a subnet template checkout")
    logging = types.SimpleNamespace(info=lambda *args: None)
    monkeypatch.setitem(sys.modules, "bittensor", types.SimpleNamespace(logging=logging))
    spec = importlib.util.spec_from_file_location("template_reward", REWARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.get_rewards


def vote(m, get_rewards, broken):
    """Every validator asks every miner its own question and votes with the template's scores."""
    miners = m.miners()
    for query, v in enumerate(m.validators(), start=100):
        answers = [query * 2 + (1 if uid in broken else 0) for uid in miners]
        scores = get_rewards(None, query, answers)
        m.weights[v] = 0
        m.weights[v, miners] = scores / scores.sum()


def test_only_correct_miners_are_paid(make_subnet, run_yuma, get_rewards):
    m = make_subnet(n=48, validators=6, seed=7)
    broken = m.miners()[:10]
    vote(m, get_rewards, broken)
    paid = run_yuma(m.weights, m.stake, m.validator_permit)
    assert paid.incentive[broken].sum() == 0
    assert paid.validator_trust[m.validators()].min() > 0.99


def test_copied_weights_cannot_be_told_from_real_work(make_subnet_series, lint_subnet, run_yuma, get_rewards):
    before, now = make_subnet_series(n=48, validators=6, seed=7, epochs=2)
    assert "SL301" not in {f.code for f in lint_subnet(now).findings}      # noisy, graded scores: nothing to report

    broken = now.miners()[:10]
    vote(before, get_rewards, broken)
    vote(now, get_rewards, broken)
    copier = now.validators()[-1]
    now.weights[copier] = before.weights[now.validators()[0]]              # asks no miner, repeats an old vote

    found = {f.code: f for f in lint_subnet(now).findings}
    assert "SL301" in found and copier in found["SL301"].uids
    print("SL301 [%s] %s" % (found["SL301"].severity, found["SL301"].message))

    paid = run_yuma(now.weights, now.stake, now.validator_permit)
    per_stake = paid.dividends[now.validators()] / now.stake[now.validators()]
    print("dividends per stake, copier / honest: %.4f" % (per_stake[-1] / per_stake[0]))
    assert per_stake == pytest.approx(per_stake[0])
