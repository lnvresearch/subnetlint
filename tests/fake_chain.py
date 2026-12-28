"""A fake JSON-RPC node that serves an encoded synthetic metagraph from a dict."""
import struct

import numpy as np

from subnetlint import chain as C


def compact(n):
    if n < 64:
        return bytes([n << 2])
    if n < 16384:
        return struct.pack("<H", (n << 2) | 1)
    return struct.pack("<I", (n << 2) | 2)


def vec(vals, fmt):
    return compact(len(vals)) + b"".join(struct.pack(fmt, int(v)) for v in vals)


def build_storage(m, pubs):
    nu = C.u16(m.netuid)
    n = m.n
    st = {}

    def put(item, val):
        st[C.netuid_key(item, m.netuid)] = val

    st[C.prefix("TaoWeight")] = struct.pack("<Q", int(0.18 * 2 ** 64))
    put("SubnetworkN", struct.pack("<H", n))
    put("Incentive", vec(np.round(m.incentive * C.U16), "<H"))
    put("Dividends", vec(np.round(m.dividends * C.U16), "<H"))
    put("Consensus", vec(np.round(m.consensus * C.U16), "<H"))
    put("ValidatorTrust", vec(np.round(m.validator_trust * C.U16), "<H"))
    put("Emission", vec(np.round(m.emission * C.RAO), "<Q"))
    put("ValidatorPermit", vec(m.validator_permit.astype(int), "<B"))
    put("Active", vec(m.active.astype(int), "<B"))
    put("LastUpdate", vec(m.last_update, "<Q"))
    p = m.params
    for item, val, fmt in (("Tempo", p.tempo, "<H"), ("ImmunityPeriod", p.immunity_period, "<H"),
                           ("ActivityCutoff", 1, "<H"),        # still on chain, no longer read
                           ("ActivityCutoffFactorMilli", p.activity_cutoff * 1000 // p.tempo + 1, "<I"), ("MinAllowedWeights", p.min_allowed_weights, "<H"),
                           ("MaxWeightsLimit", p.max_weights_limit, "<H"), ("WeightsSetRateLimit", p.weights_rate_limit, "<Q"),
                           ("CommitRevealWeightsEnabled", int(p.commit_reveal), "<B"), ("MaxAllowedUids", p.max_allowed_uids, "<H"),
                           ("Burn", 0, "<Q")):
        put(item, struct.pack(fmt, val))
    for i in range(n):
        st[C.prefix("Keys") + nu + C.u16(i)] = pubs[i]
        st[C.prefix("BlockAtRegistration") + nu + C.u16(i)] = struct.pack("<Q", int(m.registered_at[i]))
        st[C.prefix("TotalHotkeyAlpha") + C.blake2_128_concat(pubs[i]) + nu] = struct.pack("<Q", int(m.stake[i] * C.RAO))
        ep = m.axons[i]
        if ep:
            ip, port = ep.split(":")
            ipi = int.from_bytes(bytes(int(x) for x in ip.split(".")), "big")
            st[C.prefix("Axons") + nu + C.blake2_128_concat(pubs[i])] = (
                struct.pack("<QI", 1, 1) + ipi.to_bytes(16, "little") + struct.pack("<HBBBB", int(port), 4, 0, 0, 0))
        if m.validator_permit[i]:
            st[C.prefix("TotalHotkeyAlpha") + C.blake2_128_concat(pubs[i]) + C.u16(0)] = struct.pack("<Q", 100 * int(C.RAO))
            nz = np.flatnonzero(m.weights[i])
            vals = np.round(m.weights[i][nz] / m.weights[i][nz].sum() * C.U16)
            st[C.prefix("Weights") + nu + C.u16(i)] = compact(len(nz)) + b"".join(
                struct.pack("<HH", int(j), int(v)) for j, v in zip(nz, vals))
    return st


class FakeClient(C.Client):
    def __init__(self, storage, block):
        super().__init__("finney")
        self.storage, self.blk = storage, block

    def call(self, method, params=None):
        if method == "chain_getFinalizedHead":
            return "0xabc"
        if method == "chain_getBlockHash":
            return "0xabc"
        if method == "chain_getHeader":
            return {"number": hex(self.blk)}
        if method == "state_queryStorageAt":
            ks = params[0]
            return [{"block": "0xabc", "changes": [[k, ("0x" + self.storage[bytes.fromhex(k[2:])].hex())
                                                    if bytes.fromhex(k[2:]) in self.storage else None] for k in ks]}]
        if method == "state_getStorage":
            v = self.storage.get(bytes.fromhex(params[0][2:]))
            return "0x" + v.hex() if v is not None else None
        if method == "state_getKeysPaged":
            return ["0x" + k.hex() for k in sorted(self.storage) if k.startswith(bytes.fromhex(params[0][2:]))][:params[1]]
        raise AssertionError(method)
