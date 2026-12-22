import numpy as np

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
