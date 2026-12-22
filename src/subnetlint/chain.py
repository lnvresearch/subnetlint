"""Read-only access to a public Bittensor node over plain JSON-RPC (HTTP).

No wallet, no signing, no SDK: only ``state_*`` / ``chain_*`` read calls.
Storage keys are built by hand (twox128 pallet/item prefix + SCALE-encoded
keys) and values are decoded with a few tiny SCALE helpers, so the package
installs with numpy alone.
"""
from __future__ import annotations

import hashlib
import json
import struct
import time
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from concurrent.futures import ThreadPoolExecutor

from .model import Metagraph, Params

ENDPOINTS = {
    "finney": "https://entrypoint-finney.opentensor.ai:443",
    "test": "https://test.finney.opentensor.ai:443",
    "lite": "https://lite.chain.opentensor.ai",
    "archive": "https://archive.chain.opentensor.ai:443",
}
U16 = 65535.0
# What the runtime uses when a subnet has never set a parameter (little-endian, from the runtime metadata at block 9779062).
# An absent storage key means "default", not zero.
DEFAULTS = {
    "Tempo": "6801", "ImmunityPeriod": "0010", "ActivityCutoff": "8813", "MinAllowedWeights": "0004",
    "MaxWeightsLimit": "ffff", "WeightsSetRateLimit": "6400000000000000", "CommitRevealWeightsEnabled": "01",
    "MaxAllowedUids": "0001",
}
RAO = 1e9
PALLET = "SubtensorModule"

# --------------------------------------------------------------- hashing ---
_M = (1 << 64) - 1
_P1, _P2, _P3, _P4, _P5 = (11400714785074694791, 14029467366897019727,
                           1609587929392839161, 9650029242287828579, 2870177450012600261)


def _rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & _M


def _round(acc: int, inp: int) -> int:
    return (_rotl((acc + inp * _P2) & _M, 31) * _P1) & _M


def _merge(acc: int, val: int) -> int:
    return ((acc ^ _round(0, val)) * _P1 + _P4) & _M


def xxh64(data: bytes, seed: int = 0) -> int:
    """Pure-python XXH64 (needed for Substrate ``Twox128`` storage prefixes)."""
    n = len(data)
    p = 0
    if n >= 32:
        v = [(seed + _P1 + _P2) & _M, (seed + _P2) & _M, seed & _M, (seed - _P1) & _M]
        while p <= n - 32:
            for k in range(4):
                v[k] = _round(v[k], struct.unpack_from("<Q", data, p + 8 * k)[0])
            p += 32
        h = (_rotl(v[0], 1) + _rotl(v[1], 7) + _rotl(v[2], 12) + _rotl(v[3], 18)) & _M
        for k in range(4):
            h = _merge(h, v[k])
    else:
        h = (seed + _P5) & _M
    h = (h + n) & _M
    while p + 8 <= n:
        h ^= _round(0, struct.unpack_from("<Q", data, p)[0])
        h = (_rotl(h, 27) * _P1 + _P4) & _M
        p += 8
    if p + 4 <= n:
        h ^= (struct.unpack_from("<I", data, p)[0] * _P1) & _M
        h = (_rotl(h, 23) * _P2 + _P3) & _M
        p += 4
    while p < n:
        h ^= (data[p] * _P5) & _M
        h = (_rotl(h, 11) * _P1) & _M
        p += 1
    h ^= h >> 33
    h = (h * _P2) & _M
    h ^= h >> 29
    h = (h * _P3) & _M
    h ^= h >> 32
    return h


def twox128(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<Q", xxh64(b, 0)) + struct.pack("<Q", xxh64(b, 1))


def blake2_128_concat(b: bytes) -> bytes:
    return hashlib.blake2b(b, digest_size=16).digest() + b


def prefix(item: str) -> bytes:
    return twox128(PALLET) + twox128(item)


def u16(x: int) -> bytes:
    return struct.pack("<H", x)


# ------------------------------------------------------------------ SS58 ---
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def ss58(pub: bytes, fmt: int = 42) -> str:
    body = bytes([fmt]) + pub
    body += hashlib.blake2b(b"SS58PRE" + body, digest_size=64).digest()[:2]
    num = int.from_bytes(body, "big")
    out = ""
    while num:
        num, r = divmod(num, 58)
        out = _B58[r] + out
    pad = len(body) - len(body.lstrip(b"\0"))
    return "1" * pad + out


# ----------------------------------------------------------------- SCALE ---
def compact(b: bytes, p: int = 0) -> Tuple[int, int]:
    mode = b[p] & 3
    if mode == 0:
        return b[p] >> 2, p + 1
    if mode == 1:
        return (b[p] | b[p + 1] << 8) >> 2, p + 2
    if mode == 2:
        return int.from_bytes(b[p:p + 4], "little") >> 2, p + 4
    ln = (b[p] >> 2) + 4
    return int.from_bytes(b[p + 1:p + 1 + ln], "little"), p + 1 + ln


def dec_vec(b: Optional[bytes], width: int) -> np.ndarray:
    if not b:
        return np.zeros(0)
    n, p = compact(b)
    dt = {1: "<u1", 2: "<u2", 8: "<u8"}[width]
    return np.frombuffer(b, dtype=dt, count=n, offset=p).astype(np.float64)


def dec_pairs(b: Optional[bytes]) -> Tuple[np.ndarray, np.ndarray]:
    if not b:
        return np.zeros(0, dtype=int), np.zeros(0)
    n, p = compact(b)
    a = np.frombuffer(b, dtype="<u2", count=2 * n, offset=p).reshape(n, 2)
    return a[:, 0].astype(int), a[:, 1].astype(np.float64)


def dec_int(b: Optional[bytes], width: int) -> int:
    return int.from_bytes(b[:width], "little") if b else 0


def dec_param(item: str, b: Optional[bytes], width: int) -> int:
    """Decode a hyperparameter, falling back to the runtime default if the subnet never set it."""
    if b is None and item in DEFAULTS:
        b = bytes.fromhex(DEFAULTS[item])
    return dec_int(b, width)


def dec_axon(b: Optional[bytes]) -> Optional[str]:
    """Return ``ip:port`` (None when the neuron never served an axon)."""
    if not b or len(b) < 34:
        return None
    ip = int.from_bytes(b[12:28], "little")
    port = struct.unpack_from("<H", b, 28)[0]
    ip_type = b[30]
    if ip == 0 or port == 0:
        return None
    if ip_type == 4:
        s = ".".join(str((ip >> sh) & 255) for sh in (24, 16, 8, 0))
    else:
        s = "[%s]" % ":".join("%x" % ((ip >> sh) & 0xFFFF) for sh in range(112, -1, -16))
    return "%s:%d" % (s, port)


# ---------------------------------------------------------------- client ---
class RpcError(RuntimeError):
    pass


class Client:
    def __init__(self, network: str = "finney", timeout: float = 60.0, retries: int = 7):
        self.url = ENDPOINTS.get(network, network)
        self.network = network if network in ENDPOINTS else "custom"
        self.timeout = timeout
        self.retries = retries
        self._id = 0

    def call(self, method: str, params: Optional[list] = None) -> Any:
        last: Optional[Exception] = None
        for attempt in range(self.retries):
            try:
                self._id += 1
                body = json.dumps({"id": self._id, "jsonrpc": "2.0", "method": method,
                                   "params": params or []}).encode()
                req = urllib.request.Request(self.url, body, {"Content-Type": "application/json",
                                                              "User-Agent": "subnetlint"})
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = json.load(r)
                if "error" in out:
                    raise RpcError("%s: %s" % (method, out["error"]))
                return out["result"]
            except RpcError:
                raise
            except Exception as e:  # network hiccup: retry with backoff
                last = e
                time.sleep(min(30.0, 2.0 ** (attempt + 1)))
        raise RpcError("%s failed after %d attempts: %s" % (method, self.retries, last))

    # -- storage helpers (all reads pinned to one block hash) -----------------
    def head(self) -> Tuple[str, int]:
        h = self.call("chain_getFinalizedHead")
        hdr = self.call("chain_getHeader", [h])
        return h, int(hdr["number"], 16)

    def query(self, keys: Sequence[bytes], at: str, chunk: int = 300, workers: int = 2) -> List[Optional[bytes]]:
        batches = [["0x" + k.hex() for k in keys[i:i + chunk]] for i in range(0, len(keys), chunk)]

        def run(ks: List[str]) -> List[Optional[bytes]]:
            got: Dict[str, Optional[bytes]] = {}
            for blk in self.call("state_queryStorageAt", [ks, at]):
                for k, v in blk["changes"]:
                    got[k] = bytes.fromhex(v[2:]) if v else None
            return [got.get(k) for k in ks]

        out: List[Optional[bytes]] = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for part in ex.map(run, batches):
                out.extend(part)
        return out

    def one(self, key: bytes, at: str) -> Optional[bytes]:
        v = self.call("state_getStorage", ["0x" + key.hex(), at])
        return bytes.fromhex(v[2:]) if v else None

    def list_netuids(self, at: Optional[str] = None) -> List[int]:
        pre = "0x" + prefix("NetworksAdded").hex()
        nets: List[int] = []
        start = None
        while True:
            ks = self.call("state_getKeysPaged", [pre, 500, start, at] if at else [pre, 500, start])
            for k in ks:
                nets.append(struct.unpack("<H", bytes.fromhex(k[2:])[-2:])[0])
            if len(ks) < 500:
                break
            start = ks[-1]
        return sorted(set(nets))


def fetch_metagraph(netuid: int, network: str = "finney", client: Optional[Client] = None) -> Metagraph:
    """Download a full metagraph for ``netuid`` at the latest finalized block."""
    c = client or Client(network)
    at, block = c.head()
    nu = u16(netuid)
    items = [("SubnetworkN", 2), ("Incentive", 2), ("Dividends", 2), ("Consensus", 2),
             ("ValidatorTrust", 2), ("Emission", 8), ("ValidatorPermit", 1), ("Active", 1),
             ("LastUpdate", 8), ("Tempo", 2), ("ImmunityPeriod", 2), ("ActivityCutoff", 2),
             ("MinAllowedWeights", 2), ("MaxWeightsLimit", 2), ("WeightsSetRateLimit", 8),
             ("CommitRevealWeightsEnabled", 1), ("MaxAllowedUids", 2), ("Burn", 8)]
    raw0 = dict(zip([i for i, _ in items], c.query([prefix(i) + nu for i, _ in items], at)))
    n = dec_int(raw0["SubnetworkN"], 2)
    if n == 0:
        raise RpcError("subnet %d does not exist or has no neurons" % netuid)

    def vec(item: str, w: int) -> np.ndarray:
        a = dec_vec(raw0[item], w)
        if len(a) != n:  # pad/trim defensively
            a = np.resize(np.concatenate([a, np.zeros(n)])[:n], n)
        return a

    incentive = vec("Incentive", 2) / U16
    dividends = vec("Dividends", 2) / U16
    consensus = vec("Consensus", 2) / U16
    vtrust = vec("ValidatorTrust", 2) / U16
    emission = vec("Emission", 8) / RAO
    permit = vec("ValidatorPermit", 1).astype(bool)
    active = vec("Active", 1).astype(bool)
    last_update = vec("LastUpdate", 8).astype(np.int64)

    pub = c.query([prefix("Keys") + nu + u16(i) for i in range(n)], at)
    keybytes = [p if p else b"\0" * 32 for p in pub]
    hotkeys = [ss58(k) for k in keybytes]
    reg = c.query([prefix("BlockAtRegistration") + nu + u16(i) for i in range(n)], at)
    registered_at = np.array([dec_int(r, 8) for r in reg], dtype=np.int64)
    stakes = c.query([prefix("TotalHotkeyAlpha") + blake2_128_concat(k) + nu for k in keybytes], at)
    alpha = np.array([dec_int(s, 8) for s in stakes], dtype=float) / RAO
    axons_raw = c.query([prefix("Axons") + nu + blake2_128_concat(k) for k in keybytes], at)
    axons = [dec_axon(a) for a in axons_raw]

    tao_weight = dec_int(c.one(prefix("TaoWeight"), at), 8) / float(2 ** 64)
    root = np.zeros(n)
    vv = [i for i in range(n) if permit[i]]
    for i, r in zip(vv, c.query([prefix("TotalHotkeyAlpha") + blake2_128_concat(keybytes[i]) + u16(0) for i in vv], at)):
        root[i] = dec_int(r, 8) / RAO
    stake = alpha + tao_weight * root

    W = np.zeros((n, n))
    vidx = [i for i in range(n) if permit[i]]
    wraw = c.query([prefix("Weights") + nu + u16(i) for i in vidx], at)
    for i, raw in zip(vidx, wraw):
        uids, vals = dec_pairs(raw)
        ok = uids < n
        uids, vals = uids[ok], vals[ok]
        if vals.sum() > 0:
            W[i, uids] = vals / vals.sum()

    p = lambda item, w: dec_param(item, raw0[item], w)  # noqa: E731

    params = Params(
        tempo=p("Tempo", 2), immunity_period=p("ImmunityPeriod", 2),
        activity_cutoff=p("ActivityCutoff", 2), min_allowed_weights=p("MinAllowedWeights", 2),
        max_weights_limit=p("MaxWeightsLimit", 2), weights_rate_limit=p("WeightsSetRateLimit", 8),
        commit_reveal=bool(p("CommitRevealWeightsEnabled", 1)), max_allowed_uids=p("MaxAllowedUids", 2),
        burn=p("Burn", 8) / RAO,
    )
    m = Metagraph(netuid=netuid, block=block, hotkeys=hotkeys, stake=stake, incentive=incentive,
                  dividends=dividends, emission=emission, validator_trust=vtrust,
                  consensus=consensus, validator_permit=permit, active=active,
                  last_update=last_update, registered_at=registered_at, weights=W,
                  axons=axons, alpha_stake=alpha, root_stake=root, tao_weight=tao_weight, params=params, network=c.network, source="chain")
    m.validate()
    return m


def params_at(client: Client, netuid: int, block_hash: str) -> Dict[str, Any]:
    """The parameters whose defaults 0.1.0 misread, as they were at one block. Old blocks need an archive node."""
    items = [("CommitRevealWeightsEnabled", 1), ("WeightsSetRateLimit", 8), ("MaxWeightsLimit", 2)]
    raw = client.query([prefix(i) + u16(netuid) for i, _ in items], block_hash)
    cr, rate, mx = (dec_param(i, b, w) for (i, w), b in zip(items, raw))
    return {"commit_reveal": bool(cr), "weights_rate_limit": rate, "max_weights_limit": mx}
