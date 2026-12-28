"""pytest plugin (auto-registered via the ``pytest11`` entry point).

Fixtures
--------
make_subnet        factory for synthetic metagraphs (see ``subnetlint.sim.SCENARIOS``)
make_subnet_series factory for consecutive snapshots (needed for lagged-copy detection)
lint_subnet        ``lint`` bound as a fixture
run_yuma           offline consensus on plain arrays
run_forecast       next epoch of a snapshot, with changed weights or settings (``subnetlint.forecast.forecast``)
sent_weights       the weights your own code sets with the Bittensor SDK 11 or 10 during the test, which are not sent
chain_snapshot     a recorded snapshot loaded from ``--subnetlint-snapshot=FILE`` (skips if absent)
"""
from __future__ import annotations

import pytest

from .forecast import forecast
from .lint import lint as _lint_fn
from .model import load_snapshot
from .sim import gen
from .sim.yuma import yuma


def pytest_addoption(parser):
    parser.addoption("--subnetlint-snapshot", action="store", default=None,
                     help="path to a recorded subnet snapshot (.json or .json.gz)")


@pytest.fixture
def make_subnet():
    return gen.synthetic


@pytest.fixture
def make_subnet_series():
    return gen.synthetic_series


@pytest.fixture
def lint_subnet():
    return _lint_fn


@pytest.fixture
def run_yuma():
    return yuma


@pytest.fixture
def run_forecast():
    return forecast


@pytest.fixture
def sent_weights():
    from .dryrun import captured

    with captured() as sent:
        yield sent


@pytest.fixture
def chain_snapshot(request):
    path = request.config.getoption("--subnetlint-snapshot")
    if not path:
        pytest.skip("pass --subnetlint-snapshot=FILE to run against a recorded subnet")
    return load_snapshot(path)
