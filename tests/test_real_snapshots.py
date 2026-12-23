"""Offline regression tests on recorded live subnets (tests/fixtures)."""
import glob
import os

import pytest

from subnetlint import lint
from subnetlint.model import load_snapshot
from subnetlint.sim import replay

HERE = os.path.join(os.path.dirname(__file__), "fixtures")
# Recorded by 0.1.0, linted by 0.2.1. Archived manifests promise that these findings can be reproduced, so newer rules
# must not change what an older snapshot reports.
PINNED = {
    'sn1.json.gz': (45, 'SL101:high SL102:medium SL103:medium SL104:medium SL201:medium SL301:high SL401:medium SL403:low SL405:info SL503:low SL601:low'),
    'sn117.json.gz': (67, 'SL101:high SL104:low SL201:medium SL301:medium SL401:medium SL403:low SL404:low SL405:info'),
    'sn12.json.gz': (52, 'SL101:high SL102:high SL201:high SL301:medium SL401:medium SL403:low SL405:info'),
    'sn13.json.gz': (64, 'SL101:medium SL104:medium SL201:medium SL301:high SL402:low SL403:low SL404:medium SL405:info'),
    'sn139.json.gz': (71, 'SL101:high SL204:medium SL206:medium SL402:medium SL601:low'),
    'sn24.json.gz': (79, 'SL101:high SL204:medium SL403:low SL405:info SL501:low'),
    'sn5.json.gz': (64, 'SL101:medium SL103:medium SL201:high SL301:medium SL403:low SL404:medium SL601:low'),
    'sn64.json.gz': (64, 'SL101:medium SL104:low SL201:medium SL301:high SL401:medium SL403:low SL405:info SL501:medium'),
}
# Old snapshots do not record Yuma3, liquid alpha or the consensus mode; these two needed them.
KNOWN_DIVERGENT = {12, 117}


def test_every_recorded_subnet_is_pinned():
    assert {os.path.basename(f) for f in glob.glob(os.path.join(HERE, "sn*.json.gz"))} == set(PINNED)


@pytest.mark.parametrize("name", sorted(PINNED))
def test_old_snapshot_reports_the_same_findings(name):
    m = load_snapshot(os.path.join(HERE, name))
    rep = lint(m)
    score, findings = PINNED[name]
    assert m.source == "chain" and rep.score == score
    assert sorted("%s:%s" % (f.code, f.severity) for f in rep.findings) == findings.split()


@pytest.mark.parametrize("name", sorted(PINNED))
def test_old_snapshot_replays(name):
    m = load_snapshot(os.path.join(HERE, name))
    r = replay(m)["incentive_pearson"]
    assert r != r or (r < 0.9 if m.netuid in KNOWN_DIVERGENT else r > 0.9)
