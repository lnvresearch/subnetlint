"""Offline regression tests on recorded live subnets (tests/fixtures)."""
import glob
import os

import pytest

from subnetlint import lint
from subnetlint.model import load_snapshot
from subnetlint.sim import replay

KNOWN_DIVERGENT = {12, 117}
FILES = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "fixtures", "*.json.gz")))


@pytest.mark.skipif(not FILES, reason="no recorded snapshots")
@pytest.mark.parametrize("path", FILES, ids=[os.path.basename(f) for f in FILES])
def test_real_snapshot_lints_and_replays(path):
    m = load_snapshot(path)
    rep = lint(m)
    assert 0 <= rep.score <= 100 and m.source == "chain"
    assert rep.to_dict()["neurons"] == m.n
    r = replay(m)
    nan = r["incentive_pearson"] != r["incentive_pearson"]
    if m.netuid in KNOWN_DIVERGENT:       # documented in docs/FINDINGS.md: runtime behaviour the model does not capture
        assert nan or r["incentive_pearson"] < 0.9
    else:                                  # the offline consensus model should rank miners like the chain does
        assert nan or r["incentive_pearson"] > 0.9
