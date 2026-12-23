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
    # block 9781014, runtime 601
    "ActivityCutoffFactorMilli": "41360000", "Kappa": "ff7f", "BondsPenalty": "ffff", "BondsMovingAverage": "a0bb0d0000000000",
    "AlphaValues": "33b366e6", "AlphaSigmoidSteepness": "e803", "LiquidAlphaConsensusMode": "02", "MechanismCountCurrent": "01",
}
# Maps keyed by netuid use the Identity hasher unless listed here.
HASHERS = {"Yuma3On": "blake", "LiquidAlphaOn": "blake", "MechanismCountCurrent": "twox"}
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


def netuid_key(item: str, netuid: int) -> bytes:
    """Storage key of a per-subnet value."""
    nu = u16(netuid)
    kind = HASHERS.get(item)
    if kind == "blake":
        nu = blake2_128_concat(nu)
    elif kind == "twox":
        nu = struct.pack("<Q", xxh64(nu, 0)) + nu
    return prefix(item) + nu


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


def dec_family(b: Optional[bytes]) -> List[Tuple[float, bytes]]:
    """ParentKeys / ChildKeys: a list of (share of stake, hotkey)."""
    if not b:
        return []
    n, p = compact(b)
    return [(int.from_bytes(b[p + 40 * i:p + 40 * i + 8], "little") / float(2 ** 64 - 1), b[p + 40 * i + 8:p + 40 * i + 40])
            for i in range(n)]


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
                    if out["error"].get("code") == 429 or "rate limit" in str(out["error"]).lower():
                        raise OSError("rate limited by the node")          # retried below, with backoff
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


CONSENSUS_MODES = {0: "yuma", 1: "null"}
LIQUID_MODES = {0: "current", 1: "previous", 2: "auto"}


def inherit(own: Dict[bytes, float], parents: Dict[bytes, list], children: Dict[bytes, list], key: bytes) -> float:
    """Stake a hotkey really votes with: its own, minus what it delegates to child keys, plus what parents delegate to it."""
    kept = max(0.0, 1.0 - sum(share for share, _ in children.get(key, [])))
    return own.get(key, 0.0) * kept + sum(share * own.get(p, 0.0) for share, p in parents.get(key, []))


def fetch_metagraph(netuid: int, network: str = "finney", client: Optional[Client] = None,
                    at: Optional[str] = None) -> Metagraph:
    """Download a full metagraph for ``netuid`` at block hash ``at`` (default: the latest finalized block)."""
    c = client or Client(network)
    if at is None:
        at, block = c.head()
    else:
        block = int(c.call("chain_getHeader", [at])["number"], 16)
    nu = u16(netuid)
    items = ["SubnetworkN", "Incentive", "Dividends", "Consensus", "ValidatorTrust", "Emission", "ValidatorPermit", "Active",
             "LastUpdate", "Tempo", "ImmunityPeriod", "ActivityCutoffFactorMilli", "MinAllowedWeights", "MaxWeightsLimit",
             "WeightsSetRateLimit", "CommitRevealWeightsEnabled", "MaxAllowedUids", "Burn", "SubnetEpochConsensus", "Kappa",
             "Yuma3On", "BondsPenalty", "BondsMovingAverage", "LiquidAlphaOn", "LiquidAlphaConsensusMode", "AlphaValues",
             "AlphaSigmoidSteepness", "MechanismCountCurrent", "SubnetOwner", "SubnetOwnerHotkey", "LastEpochBlock"]
    raw0 = dict(zip(items, c.query([netuid_key(i, netuid) for i in items], at)))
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
    uid_of = {k: i for i, k in enumerate(keybytes)}
    reg = c.query([prefix("BlockAtRegistration") + nu + u16(i) for i in range(n)], at)
    registered_at = np.array([dec_int(r, 8) for r in reg], dtype=np.int64)
    axons = [dec_axon(a) for a in c.query([prefix("Axons") + nu + blake2_128_concat(k) for k in keybytes], at)]

    # The chain burns or recycles miner incentive that lands on any hotkey of the subnet owner.
    owner_key = raw0["SubnetOwnerHotkey"]
    owner_uid = uid_of.get(owner_key) if owner_key else None
    owned = c.one(prefix("OwnedHotkeys") + blake2_128_concat(raw0["SubnetOwner"]), at) if raw0["SubnetOwner"] else None
    owner_keys = [owned[p:p + 32] for p in range(compact(owned)[1], len(owned), 32)] if owned else []
    owner_uids = sorted({uid_of[k] for k in owner_keys + [owner_key] if k in uid_of})

    # Effective stake. Root stake and child keys only matter for hotkeys that can vote; under Null consensus that is all.
    mode = CONSENSUS_MODES.get(dec_int(raw0["SubnetEpochConsensus"], 1), "unknown")
    voters = [k for i, k in enumerate(keybytes) if permit[i] or i == owner_uid or mode == "null"]
    fam = c.query([prefix(item) + blake2_128_concat(k) + nu for item in ("ParentKeys", "ChildKeys") for k in voters], at)
    parents = {k: dec_family(b) for k, b in zip(voters, fam)}
    children = {k: dec_family(b) for k, b in zip(voters, fam[len(voters):])}
    # Delegation from a parent whose total stake is too small is stored but has no effect, except on the parent's own subnet.
    family = sorted(set(voters) | {p for rows in parents.values() for _, p in rows})
    flags = c.query([prefix("ChildkeyThresholdSuspended") + blake2_128_concat(k) for k in family], at)
    inert = {k for k, flag in zip(family, flags) if flag is not None and k != owner_key}
    parents = {k: [r for r in rows if r[1] not in inert] for k, rows in parents.items()}
    children = {k: [] if k in inert else rows for k, rows in children.items()}
    outside = sorted({p for rows in parents.values() for _, p in rows} - set(keybytes))
    holders = keybytes + outside
    own_alpha = {k: dec_int(s, 8) / RAO for k, s in zip(holders, c.query(
        [prefix("TotalHotkeyAlpha") + blake2_128_concat(k) + nu for k in holders], at))}
    rooted = sorted(set(voters) | {p for rows in parents.values() for _, p in rows})
    own_root = {k: dec_int(s, 8) / RAO for k, s in zip(rooted, c.query(
        [prefix("TotalHotkeyAlpha") + blake2_128_concat(k) + u16(0) for k in rooted], at))}
    tao_weight = dec_int(c.one(prefix("TaoWeight"), at), 8) / float(2 ** 64)
    alpha = np.array([own_alpha[k] for k in keybytes])
    root = np.zeros(n)
    stake = alpha.copy()
    for k in voters:
        i = uid_of[k]
        root[i] = own_root[k]
        stake[i] = inherit(own_alpha, parents, children, k) + tao_weight * inherit(own_root, parents, children, k)

    W, B = np.zeros((n, n)), np.zeros((n, n))
    vidx = [uid_of[k] for k in voters]
    rows = c.query([prefix(item) + nu + u16(i) for item in ("Weights", "Bonds") for i in vidx], at)
    for i, wraw, braw in zip(vidx, rows, rows[len(vidx):]):
        for mat, raw in ((W, wraw), (B, braw)):
            uids, vals = dec_pairs(raw)
            ok = uids < n
            mat[i, uids[ok]] = vals[ok]
        if W[i].sum() > 0:
            W[i] /= W[i].sum()

    p = lambda item, w: dec_param(item, raw0[item], w)  # noqa: E731
    tempo = p("Tempo", 2)
    params = Params(
        tempo=tempo, immunity_period=p("ImmunityPeriod", 2),
        # The older ActivityCutoff item still exists but the runtime no longer reads it.
        activity_cutoff=max(1, p("ActivityCutoffFactorMilli", 4) * tempo // 1000),
        min_allowed_weights=p("MinAllowedWeights", 2),
        max_weights_limit=p("MaxWeightsLimit", 2), weights_rate_limit=p("WeightsSetRateLimit", 8),
        commit_reveal=bool(p("CommitRevealWeightsEnabled", 1)), max_allowed_uids=p("MaxAllowedUids", 2),
        burn=p("Burn", 8) / RAO,
        consensus_mode=mode,
        kappa=p("Kappa", 2), yuma3=bool(p("Yuma3On", 1)), bonds_penalty=p("BondsPenalty", 2),
        bonds_moving_avg=p("BondsMovingAverage", 8), liquid_alpha=bool(p("LiquidAlphaOn", 1)),
        liquid_alpha_mode=LIQUID_MODES.get(p("LiquidAlphaConsensusMode", 1), "auto"),
        alpha_low=p("AlphaValues", 4) & 0xFFFF, alpha_high=p("AlphaValues", 4) >> 16,
        alpha_steepness=p("AlphaSigmoidSteepness", 2), stake_threshold=dec_int(c.one(prefix("StakeThreshold"), at), 8) / RAO,
        mechanisms=p("MechanismCountCurrent", 1),
    )
    m = Metagraph(netuid=netuid, block=block, hotkeys=hotkeys, stake=stake, incentive=incentive,
                  dividends=dividends, emission=emission, validator_trust=vtrust,
                  consensus=consensus, validator_permit=permit, active=active,
                  last_update=last_update, registered_at=registered_at, weights=W,
                  axons=axons, alpha_stake=alpha, root_stake=root, tao_weight=tao_weight, bonds=B,
                  owner_uid=owner_uid, owner_uids=owner_uids, last_epoch=dec_int(raw0["LastEpochBlock"], 8),
                  params=params, network=c.network, source="chain")
    m.validate()
    return m


def params_at(client: Client, netuid: int, block_hash: str) -> Dict[str, Any]:
    """The parameters whose defaults 0.1.0 misread, as they were at one block. Old blocks need an archive node."""
    items = [("CommitRevealWeightsEnabled", 1), ("WeightsSetRateLimit", 8), ("MaxWeightsLimit", 2)]
    raw = client.query([prefix(i) + u16(netuid) for i, _ in items], block_hash)
    cr, rate, mx = (dec_param(i, b, w) for (i, w), b in zip(items, raw))
    return {"commit_reveal": bool(cr), "weights_rate_limit": rate, "max_weights_limit": mx}
