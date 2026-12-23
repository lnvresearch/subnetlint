"""Who gets the subnet's new alpha: the owner sets the split, and incentive only shares out the miners' part."""
import struct

import numpy as np
import pytest

from subnetlint import chain as C
from subnetlint import lint
from subnetlint.model import load_snapshot, save_snapshot
from subnetlint.report import render_overview, render_text
from subnetlint.report.overview import to_miners
from subnetlint.sim import synthetic
from fake_chain import FakeClient, build_storage


def paying(burn, recycle, owner, vals, miners, seed=1):
    m = synthetic(seed=seed)
    m.owner_uids, m.emission_split, m.alpha_per_block = [], [burn, recycle, owner, vals, miners], 1.0
    return m


def finding(m, code):
    return next((f for f in lint(m).findings if f.code == code), None)


def read(split=None, alpha=None, **more):
    m = synthetic(n=20, validators=4)
    st = build_storage(m, [bytes([i + 1]) * 32 for i in range(m.n)])
    if split:
        st[C.netuid_key("SubnetEmissionWeights", m.netuid)] = bytes([len(split) << 2]) + b"".join(struct.pack("<Q", int(x * (2 ** 64 - 1))) for x in split)
    if alpha:
        st[C.netuid_key("SubnetAlphaOutEmission", m.netuid)] = struct.pack("<Q", int(alpha * 1e9))
    st.update(more.get("extra", {}))
    return C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block))


def test_the_split_is_read_and_has_the_runtimes_default(tmp_path):
    m = read([0.9446, 0, 0, 0.0554, 0], 0.5)
    assert m.emission_split == pytest.approx([0.9446, 0, 0, 0.0554, 0]) and m.alpha_per_day() == pytest.approx((0, 0.0554 * 3600))
    assert read().emission_split == pytest.approx([0, 0, 0.18, 0.41, 0.41], abs=1e-4) and read().alpha_per_day() == (0, 0)
    p = str(tmp_path / "s.json.gz")
    save_snapshot(m, p)
    assert load_snapshot(p).alpha_per_day() == pytest.approx(m.alpha_per_day())


@pytest.mark.parametrize("split,severity", [
    ((0, 0, 0.18, 0.41, 0.41), None), ((0, 0, 0.3, 0.45, 0.25), None), ((0.17, 0, 0.33, 0.5, 0.0), "high"),
    ((0.8, 0, 0, 0.1, 0.1), "medium"), ((0.05, 0.1, 0.15, 0.35, 0.35), "low"),
])
def test_little_for_miners_is_a_finding(split, severity):
    f = finding(paying(*split), "SL106")
    assert (f and f.severity) == severity
    if f:
        assert ("None of the subnet's emission" in f.message) == (split[4] == 0) and "burned or recycled before anybody is paid" in f.message


def test_nothing_is_said_about_older_snapshots():
    m = paying(1, 0, 0, 0, 0)
    m.emission_split = None
    assert finding(m, "SL106") is None and to_miners(m) is None and "emission:" not in render_text(lint(m))


def test_what_reaches_miners_is_their_part_less_what_the_owner_gets_of_it():
    m = paying(0.2, 0, 0.18, 0.42, 0.2)
    top = int(np.argmax(m.incentive))
    m.owner_uids = [top]
    assert to_miners(m) == pytest.approx(0.2 * (1 - m.incentive[top] / m.incentive.sum()))
    assert lint(m).metrics["emission_to_miners"] == pytest.approx(to_miners(m))
    assert "20% for miners, 42% for validators, 18% for the owner, 20% burned or recycled; 7,200 alpha a day" in " ".join(render_text(lint(m)).split())


def test_all_incentive_withheld_is_serious_unless_the_snapshot_is_old():
    m = paying(0, 0, 0.18, 0.41, 0.41)
    top = int(m.miners()[0])
    m.incentive[:] = 0
    m.incentive[top] = 1.0
    m.owner_uids = [top]
    assert finding(m, "SL104").severity == "high"
    m.emission_split = None
    assert finding(m, "SL104").severity == "medium"


def test_the_overview_counts_subnets_that_hardly_pay_miners():
    a, b = paying(0.94, 0, 0, 0.06, 0), paying(0, 0, 0.18, 0.41, 0.41)
    a.netuid, b.netuid, a.network, b.network = 1, 2, "test", "finney"
    page = render_overview([lint(a), lint(b)])
    assert "<b>1 of 2</b><span class=\"sub\">subnets where miners get less than a tenth" in page
    assert "--netuid 1 --block %d --network test<" % a.block in page and "--netuid 2 --block %d<" % b.block in page


def test_bonds_left_from_before_null_consensus_are_read():
    """The first Yuma epoch after Null consensus counts every bond row, also those of uids without a permit."""
    m = synthetic(n=20, validators=4)
    other = int(m.miners()[0])
    key = C.prefix("Bonds") + C.u16(m.netuid) + C.u16(other)
    row = {key: bytes([1 << 2]) + struct.pack("<HH", 3, 500)}
    assert not read(extra=row).bonds[other].any()
    null = read(extra={**row, C.netuid_key("SubnetEpochConsensus", m.netuid): b"\x01"})
    assert null.null_consensus and null.bonds[other, 3] == 500 and not null.weights[other].any()


def test_emission_for_other_subnets_is_named():
    m = paying(0.07, 0, 0.33, 0.5, 0.0)
    assert m.emission_elsewhere == pytest.approx(0.1)
    assert "10% buys service credits (gamma) of other subnets" in finding(m, "SL106").message
    assert "10% for service credits (gamma) of other subnets" in render_text(lint(m), width=200)
    assert "gamma" not in render_text(lint(paying(0, 0, 0.18, 0.41, 0.41)), width=200)
