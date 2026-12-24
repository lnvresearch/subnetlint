import numpy as np
import pytest

from subnetlint import chain as C
from subnetlint.sim import synthetic
from fake_chain import FakeClient, build_storage


def test_xxh64_known_vectors():
    assert C.xxh64(b"", 0) == 0xEF46DB3751D8E999
    assert C.xxh64(b"abc", 0) == 0x44BC2CF5AD770999


def test_twox128_matches_substrate_system_account_prefix():
    key = C.twox128("System") + C.twox128("Account")
    assert key.hex() == "26aa394eea5630e07c48ae0c9558cef7b99d880ec681799c0cf30e8886371da9"


def test_ss58_alice():
    pub = bytes.fromhex("d43593c715fdd31c61141abd04a99fd6822c8558854ccde39a5684e7a56da27d")
    assert C.ss58(pub) == "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"


def test_compact_roundtrip():
    from fake_chain import compact
    for n in (0, 5, 63, 64, 255, 1000, 16383, 20000):
        assert C.compact(compact(n))[0] == n


def test_a_value_cut_short_is_not_a_smaller_value():
    assert C.dec_int(b"\x68\x01", 2) == 360 and C.dec_int(None, 8) == 0
    for read in (lambda: C.dec_int(b"\x68", 2), lambda: C.dec_name(b"\x10abc"), lambda: C.dec_family(b"\x04" + bytes(39))):
        with pytest.raises(ValueError):
            read()


def test_axon_decode():
    raw = (b"\0" * 12) + (int.from_bytes(bytes([203, 0, 113, 7]), "big")).to_bytes(16, "little") + (8091).to_bytes(2, "little") + bytes([4, 0, 0, 0])
    assert C.dec_axon(raw) == "203.0.113.7:8091"
    assert C.dec_axon(b"\0" * 34) is None


def test_fetch_metagraph_roundtrip_through_fake_node():
    m = synthetic(n=40, validators=6, seed=3, scenarios=["sybil"])
    pubs = [bytes([i + 1]) * 32 for i in range(m.n)]
    client = FakeClient(build_storage(m, pubs), block=m.block)
    got = C.fetch_metagraph(m.netuid, client=client)
    assert got.n == m.n and got.block == m.block
    assert got.hotkeys == [C.ss58(p) for p in pubs]
    assert np.allclose(got.incentive, m.incentive, atol=1e-4)
    assert np.allclose(got.alpha_stake, m.stake, rtol=1e-6)
    v = m.validator_permit
    assert np.allclose(got.root_stake[v], 100.0) and (got.root_stake[~v] == 0).all()
    assert abs(got.tao_weight - 0.18) < 1e-6
    assert np.allclose(got.stake[v], m.stake[v] + 0.18 * 100.0, rtol=1e-6)
    assert np.allclose(got.weights, m.weights, atol=1e-3)
    assert (got.validator_permit == m.validator_permit).all()
    assert got.axons == m.axons or sum(a is not None for a in got.axons) > 0
    assert got.params.commit_reveal == m.params.commit_reveal


def test_unset_parameters_use_the_runtime_default():
    from subnetlint.chain import dec_param

    assert dec_param("CommitRevealWeightsEnabled", None, 1) == 1      # never set: on
    assert dec_param("CommitRevealWeightsEnabled", b"\x00", 1) == 0   # set to off
    assert dec_param("WeightsSetRateLimit", None, 8) == 100
    assert dec_param("MaxWeightsLimit", None, 2) == 65535


def fetched(m, change=None):
    pubs = [bytes([i + 1]) * 32 for i in range(m.n)]
    st = build_storage(m, pubs)
    if change:
        change(st, pubs)
    return C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block))


def family(*rows):
    from fake_chain import compact
    return compact(len(rows)) + b"".join(int(s * (2 ** 64 - 1)).to_bytes(8, "little") + k for s, k in rows)


def test_child_key_delegation_moves_stake_the_way_the_runtime_does():
    m = synthetic(n=40, validators=6, seed=3)
    outside = b"\xee" * 32
    nu = C.u16(m.netuid)

    def change(st, pubs):
        key = lambda item, k: C.prefix(item) + C.blake2_128_concat(k) + nu  # noqa: E731
        st[key("ChildKeys", pubs[0])] = family((0.75, pubs[1]))
        st[key("ParentKeys", pubs[1])] = family((0.75, pubs[0]), (0.5, outside))
        st[key("TotalHotkeyAlpha", outside)] = (1000 * 10 ** 9).to_bytes(8, "little")
        st[C.prefix("TotalHotkeyAlpha") + C.blake2_128_concat(outside) + C.u16(0)] = (400 * 10 ** 9).to_bytes(8, "little")

    plain, got = fetched(m), fetched(m, change)
    assert np.isclose(got.stake[0], 0.25 * plain.stake[0], rtol=1e-6)
    assert np.isclose(got.stake[1], plain.stake[1] + 0.75 * plain.stake[0] + 0.5 * (1000 + 0.18 * 400), rtol=1e-6)
    assert np.isclose(got.alpha_stake[0], plain.alpha_stake[0])          # own holdings are reported unchanged
    assert np.allclose(got.stake[2:], plain.stake[2:])

    def suspended(st, pubs):
        change(st, pubs)
        st[C.prefix("ChildkeyThresholdSuspended") + C.blake2_128_concat(pubs[0])] = b""

    got = fetched(m, suspended)                  # stored, but without effect
    assert np.isclose(got.stake[0], plain.stake[0], rtol=1e-6)
    assert np.isclose(got.stake[1], plain.stake[1] + 0.5 * (1000 + 0.18 * 400), rtol=1e-6)


def test_owner_uids_come_from_the_owner_coldkey_and_hotkey():
    from fake_chain import compact
    m = synthetic(n=40, validators=6, seed=3)

    def change(st, pubs):
        cold = b"\xcc" * 32
        st[C.netuid_key("SubnetOwner", m.netuid)] = cold
        st[C.netuid_key("SubnetOwnerHotkey", m.netuid)] = pubs[30]
        st[C.prefix("OwnedHotkeys") + C.blake2_128_concat(cold)] = compact(2) + pubs[12] + b"\xdd" * 32

    got = fetched(m, change)
    assert got.owner_uid == 30 and got.owner_uids == [12, 30]
    assert 30 not in got.miners() and 12 not in got.miners()


def test_consensus_settings_and_their_hashers():
    m = synthetic(n=40, validators=6, seed=3)

    def change(st, pubs):
        st[C.prefix("Yuma3On") + C.blake2_128_concat(C.u16(m.netuid))] = b"\x01"
        st[C.netuid_key("MechanismCountCurrent", m.netuid)] = b"\x02"
        st[C.netuid_key("SubnetEpochConsensus", m.netuid)] = b"\x01"
        st[C.netuid_key("Tempo", m.netuid)] = C.u16(720)
        st[C.netuid_key("ActivityCutoffFactorMilli", m.netuid)] = (2000).to_bytes(4, "little")

    p, q = fetched(m).params, fetched(m, change).params
    assert (p.consensus_mode, p.kappa, p.yuma3, p.bonds_penalty, p.bonds_moving_avg) == ("yuma", 32767, False, 65535, 900000)
    assert (p.alpha_low, p.alpha_high, p.alpha_steepness, p.liquid_alpha_mode, p.mechanisms) == (45875, 58982, 1000, "auto", 1)
    assert (q.consensus_mode, q.yuma3, q.mechanisms, q.activity_cutoff) == ("null", True, 2, 1440)


def test_version_3_snapshot_roundtrip(tmp_path):
    from subnetlint.model import load_snapshot, save_snapshot
    m = synthetic(seed=1)
    m.owner_uid, m.owner_uids = 9, [9, 11]
    save_snapshot(m, str(tmp_path / "s.json.gz"))
    g = load_snapshot(str(tmp_path / "s.json.gz"))
    assert (g.bonds == m.bonds).all() and g.params == m.params
    assert (g.owner_uid, g.owner_uids, g.last_epoch) == (9, [9, 11], m.last_epoch)
