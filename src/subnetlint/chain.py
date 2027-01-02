"""Read-only access to a public Bittensor node over plain JSON-RPC (HTTP).

No wallet, no signing, no SDK: only ``state_*`` / ``chain_*`` read calls.
Storage keys are built by hand (twox128 pallet/item prefix + SCALE-encoded
keys) and values are decoded with a few tiny SCALE helpers, so the package
installs with numpy alone.
"""
from __future__ import annotations

import functools
import hashlib
import http.client
import json
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import numpy as np

from .model import Mechanism, Metagraph, Params, printable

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
    # block 9785384, runtime 602: nothing burned or recycled, 18% for the owner, 41% each for validators and miners
    "SubnetEmissionWeights": "1400000000000000000000000000000000142e142e142e142ef5e8f5e8f5e8f568f6e8f5e8f5e8f568",
}
# Maps keyed by netuid use the Identity hasher unless listed here.
HASHERS = {"Yuma3On": "blake", "LiquidAlphaOn": "blake", "MechanismCountCurrent": "twox", "MechanismEmissionSplit": "twox",
           "SubnetIdentitiesV3": "blake", "RevealPeriodEpochs": "twox", "TimelockedWeightCommits": "twox"}
MECHANISM_STRIDE = 4096     # mechanism k of subnet n is stored under n + k * 4096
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
    if len(b) < p + 40 * n:
        raise ValueError("a list cut short")
    return [(int.from_bytes(b[p + 40 * i:p + 40 * i + 8], "little") / float(2 ** 64 - 1), b[p + 40 * i + 8:p + 40 * i + 40])
            for i in range(n)]


def dec_int(b: Optional[bytes], width: int) -> int:
    if b and len(b) < width:                           # a number cut short would be read as a smaller one
        raise ValueError("%d bytes where the chain stores %d" % (len(b), width))
    return int.from_bytes(b[:width], "little") if b else 0


def dec_param(item: str, b: Optional[bytes], width: int) -> int:
    """Decode a hyperparameter, falling back to the runtime default if the subnet never set it."""
    if b is None and item in DEFAULTS:
        b = bytes.fromhex(DEFAULTS[item])
    return dec_int(b, width)


def dec_name(b: Optional[bytes]) -> str:
    """The subnet's name, the first field of its identity. Anybody can put anything there, so only printable text is kept."""
    if not b:
        return ""
    n, p = compact(b)
    if len(b) < p + n:
        raise ValueError("a name cut short")
    return printable(b[p:p + n].decode("utf-8", "replace"), 40)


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


class UnknownSubnet(RpcError):
    """The node works, but there is no such subnet."""


def _readable(read: Callable) -> Callable:
    """Turn an answer that makes no sense into an ``RpcError``."""
    @functools.wraps(read)
    def checked(self, *args, **kw):
        try:
            return read(self, *args, **kw)
        except (struct.error, LookupError, TypeError, ValueError, AttributeError) as ex:
            raise RpcError("%s sent an answer that cannot be read (%s: %s)" % (self._parts.hostname, type(ex).__name__, str(ex)[:120])) from ex
    return checked


class Client:
    def __init__(self, network: str = "finney", timeout: float = 60.0, retries: int = 7,
                 on_wait: Optional[Callable[[str], None]] = None):
        self.url = ENDPOINTS.get(network, network)
        parts = urlsplit(self.url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("unknown network %r: use %s, or the http(s) URL of a node" % (network, ", ".join(ENDPOINTS)))
        self.network = network if network in ENDPOINTS else "custom"
        self.timeout = timeout
        self.retries = retries
        self.on_wait = on_wait           # told why a call has to wait, so that a user does not stare at nothing
        self._id = 0
        self._gone: set = set()          # blocks this node has dropped
        self._archive: Optional["Client"] = None
        self._reached = False            # has this node ever answered? If so, an error is more likely a hiccup than a typo
        self._parts = parts
        self._local = threading.local()  # one kept-alive connection per thread
        # http.client knows nothing about proxies; leave those to urllib.
        self._proxied = parts.scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(parts.hostname)

    def _post(self, body: bytes) -> bytes:
        head = {"Content-Type": "application/json", "User-Agent": "subnetlint"}
        if self._proxied:
            with urllib.request.urlopen(urllib.request.Request(self.url, body, head), timeout=self.timeout) as r:
                data = self._read(r)
            self._reached = True
            return data
        con = getattr(self._local, "con", None)
        if con is None:
            kind = http.client.HTTPSConnection if self._parts.scheme == "https" else http.client.HTTPConnection
            con = self._local.con = kind(self._parts.hostname, self._parts.port, timeout=self.timeout)
        path = (self._parts.path or "/") + ("?" + self._parts.query if self._parts.query else "")
        try:
            con.request("POST", path, body, head)
            r = con.getresponse()
            data = self._read(r)
        except BaseException:
            con.close()
            self._local.con = None
            raise
        if r.status != 200:
            con.close()
            self._local.con = None
            raise urllib.error.HTTPError(self.url, r.status, r.reason, r.headers, None)
        self._reached = True
        return data

    def _read(self, answer: Any) -> bytes:
        return answer.read()

    def call(self, method: str, params: Optional[list] = None) -> Any:
        if params and isinstance(params[-1], str) and params[-1] in self._gone and self._archive:
            return self._archive.call(method, params)
        last: Optional[Exception] = None
        attempt = 0
        while attempt < self.retries:
            fresh = getattr(self._local, "con", None) is None
            try:
                self._id += 1
                out = json.loads(self._post(json.dumps({"id": self._id, "jsonrpc": "2.0", "method": method,
                                                        "params": params or []}).encode()))
                if out.get("error"):
                    text = str(out["error"]).lower()
                    if out["error"].get("code") == 429 or "rate limit" in text or "timeout" in text:       # retried below, with backoff
                        raise OSError("the node had no time for the request" if "timeout" in text else "rate limited by the node")
                    if params and self.network == "finney" and self.url != ENDPOINTS["archive"] and ("unknownblock" in text or "discarded" in text):
                        # A public node may still give one value of an old block from a cache and have dropped the rest, so ``pinned`` cannot tell.
                        self._archive = self._archive or archive_of(self)
                        self._gone.add(params[-1])
                        return self._archive.call(method, params)
                    raise RpcError("%s: %s" % (method, out["error"]))
                return out["result"]
            except RpcError:
                raise
            except (ConnectionError, http.client.HTTPException) as e:
                last = e
                if not fresh and not isinstance(e, ConnectionRefusedError):
                    continue                           # the node closed an idle connection: just open a new one
            except Exception as e:  # network hiccup: retry with backoff
                last = e
            attempt += 1
            cause = getattr(last, "reason", None) or last
            hopeless = not self._reached and (isinstance(cause, (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)) or (
                isinstance(last, urllib.error.HTTPError) and last.code in (301, 302, 307, 308, 401, 403, 404, 405)))
            if hopeless and attempt >= 2:
                raise RpcError("cannot reach %s: %s" % (self._parts.hostname, last))
            if attempt < self.retries:
                asked = last.headers.get("Retry-After", "") if isinstance(last, urllib.error.HTTPError) and last.headers else ""
                pause = 0.5 if hopeless else min(60.0, float(asked)) if asked.isdigit() else min(30.0, 2.0 ** attempt)
                if self.on_wait and not hopeless:
                    self.on_wait("%s: %s, trying again in %.0f s" % (self._parts.hostname, last, pause))
                time.sleep(pause)
        raise RpcError("%s failed after %d attempts: %s" % (method, self.retries, last))

    # -- storage helpers (all reads pinned to one block hash) -----------------
    @_readable
    def head(self) -> Tuple[str, int]:
        h = self.call("chain_getFinalizedHead")
        return h, self.number(h)

    @_readable
    def number(self, at: str) -> int:
        hdr = self.call("chain_getHeader", [at])
        if not hdr:
            raise RpcError("the node does not know block %s" % at)
        return int(hdr["number"], 16)

    def hash_of(self, block: int) -> str:
        h = self.call("chain_getBlockHash", [block])
        if not h or not isinstance(h, str):                      # without a hash, a node would answer for its latest block instead
            raise RpcError("the node does not know block %d" % block)
        return h

    @_readable
    def query(self, keys: Sequence[bytes], at: str, chunk: int = 300, workers: int = 3) -> List[Optional[bytes]]:
        batches = [["0x" + k.hex() for k in keys[i:i + chunk]] for i in range(0, len(keys), chunk)]

        def run(ks: List[str]) -> List[Optional[bytes]]:
            got: Dict[str, Optional[bytes]] = {}
            for blk in self.call("state_queryStorageAt", [ks, at]) or []:
                for k, v in blk["changes"]:
                    got[k] = bytes.fromhex(v[2:]) if v else None
            if not all(k in got for k in ks):          # a value that is not set comes as null, not as nothing
                raise RpcError("the node left out %d of %d values" % (sum(k not in got for k in ks), len(ks)))
            return [got[k] for k in ks]

        if len(batches) <= 1:
            return run(batches[0]) if batches else []
        if not hasattr(self, "_pool"):
            self._pool = ThreadPoolExecutor(max_workers=workers)      # kept, and with it the connection of each thread
        return [v for part in self._pool.map(run, batches) for v in part]

    @_readable
    def one(self, key: bytes, at: str) -> Optional[bytes]:
        v = self.call("state_getStorage", ["0x" + key.hex(), at])
        return bytes.fromhex(v[2:]) if v else None

    @_readable
    def list_netuids(self, at: Optional[str] = None) -> List[int]:
        pre = "0x" + prefix("NetworksAdded").hex()
        nets: List[int] = []
        start = None
        while True:
            ks = self.call("state_getKeysPaged", [pre, 500, start, at] if at else [pre, 500, start]) or []
            for k in ks:
                nets.append(struct.unpack("<H", bytes.fromhex(k[2:])[-2:])[0])
            if len(ks) < 500 or ks[-1] == start or len(nets) > 65536:
                break
            start = ks[-1]
        if not nets:
            raise RpcError("%s knows no subnets: is it a node of the Bittensor chain?" % self._parts.hostname)
        return sorted(set(nets))


CONSENSUS_MODES = {0: "yuma", 1: "null"}
LIQUID_MODES = {0: "current", 1: "previous", 2: "auto"}


def inherit(own: Dict[bytes, float], parents: Dict[bytes, list], children: Dict[bytes, list], key: bytes) -> float:
    """Stake a hotkey really votes with: its own, minus what it delegates to child keys, plus what parents delegate to it."""
    kept = max(0.0, 1.0 - sum(share for share, _ in children.get(key, [])))
    return own.get(key, 0.0) * kept + sum(share * own.get(p, 0.0) for share, p in parents.get(key, []))


def archive_of(client: Client) -> Client:
    """The same chain, from a node that forgets nothing."""
    out = Client("archive", timeout=client.timeout, retries=client.retries, on_wait=client.on_wait)
    out.network = "finney"
    return out


def pinned(client: Client, block: Optional[int] = None) -> Tuple[Client, str, int]:
    """The client to read ``block`` with, its hash and its number. Default: the latest finalized block.

    Ordinary nodes keep state for a few hundred blocks only, so older blocks of the main network come from an archive node.
    """
    at, top = client.head()
    if block is None:
        return client, at, top
    if not 0 < block <= top:
        raise ValueError("block %d is not finalized yet, the latest is %d" % (block, top) if block > top else "bad block %d" % block)
    h = client.hash_of(block)
    try:
        client.one(prefix("TaoWeight"), h)
    except RpcError:
        if client.network != "finney":
            raise
        client = archive_of(client)
        h = client.hash_of(block)
    return client, h, block


def fetch_metagraph(netuid: int, network: str = "finney", client: Optional[Client] = None,
                    at: Optional[str] = None, block: Optional[int] = None) -> Metagraph:
    """Download a full metagraph for ``netuid`` at block hash ``at`` or number ``block`` (default: the latest finalized one)."""
    c = client or Client(network)
    if at is None:
        c, at, block = pinned(c, block)
    else:
        block = c.number(at)
    if netuid == 0:
        raise ValueError("subnet 0 is the root network: it has no miners and no incentive mechanism to check")
    try:
        try:
            return _read(c, netuid, at, block)
        except RpcError as ex:           # a public node is many machines, and not all of them keep the same blocks
            if c.network != "finney" or c.url == ENDPOINTS["archive"] or not any(x in str(ex) for x in ("UnknownBlock", "discarded")):
                raise
            return _read(archive_of(c), netuid, at, block)
    except (struct.error, IndexError, KeyError, TypeError, ValueError, OverflowError) as ex:
        raise RpcError("%s sent data for subnet %d that cannot be read (%s: %s)" % (c._parts.hostname, netuid, type(ex).__name__, ex)) from ex


def _read(c: Client, netuid: int, at: str, block: int) -> Metagraph:
    nu = u16(netuid)
    items = ["SubnetworkN", "Incentive", "Dividends", "Consensus", "ValidatorTrust", "Emission", "ValidatorPermit", "Active",
             "LastUpdate", "Tempo", "ImmunityPeriod", "ActivityCutoffFactorMilli", "MinAllowedWeights", "MaxWeightsLimit",
             "WeightsSetRateLimit", "CommitRevealWeightsEnabled", "MaxAllowedUids", "Burn", "SubnetEpochConsensus", "Kappa",
             "Yuma3On", "BondsPenalty", "BondsMovingAverage", "LiquidAlphaOn", "LiquidAlphaConsensusMode", "AlphaValues",
             "AlphaSigmoidSteepness", "MechanismCountCurrent", "MechanismEmissionSplit", "SubnetOwner", "SubnetOwnerHotkey",
             "LastEpochBlock", "PendingEpochAt", "SubnetIdentitiesV3", "SubnetEmissionWeights", "SubnetAlphaOutEmission",
             "WeightsVersionKey"]
    shared = ["TaoWeight", "StakeThreshold"]
    raw0 = dict(zip(items + shared, c.query([netuid_key(i, netuid) for i in items] + [prefix(i) for i in shared], at)))
    n = dec_int(raw0["SubnetworkN"], 2)
    if n == 0:
        raise UnknownSubnet("subnet %d does not exist or has no neurons" % netuid)

    def fit(a: np.ndarray) -> np.ndarray:
        return a if len(a) == n else np.concatenate([a, np.zeros(n)])[:n]      # pad/trim defensively

    def vec(item: str, w: int) -> np.ndarray:
        return fit(dec_vec(raw0[item], w))

    dividends = vec("Dividends", 2) / U16
    consensus = vec("Consensus", 2) / U16
    vtrust = vec("ValidatorTrust", 2) / U16
    emission = vec("Emission", 8) / RAO
    permit = vec("ValidatorPermit", 1).astype(bool)
    active = vec("Active", 1).astype(bool)

    # Mechanisms: all of them share the subnet's uids, stake and settings, but have their own weights, bonds and results.
    count = max(1, dec_param("MechanismCountCurrent", raw0["MechanismCountCurrent"], 1))
    ids = [netuid + k * MECHANISM_STRIDE for k in range(count)]
    own = ("LastUpdate", "Incentive") + (("ConsensusByMechanism",) if count > 1 else ())

    # One round trip for everything that needs only the uids.
    regs = [prefix("Keys") + nu + u16(i) for i in range(n)] + [prefix("BlockAtRegistration") + nu + u16(i) for i in range(n)]
    owned_key = [prefix("OwnedHotkeys") + blake2_128_concat(raw0["SubnetOwner"])] if raw0["SubnetOwner"] else []
    got = c.query(regs + [prefix(i) + u16(x) for x in ids for i in own] + owned_key, at)
    keybytes = [p if p else b"\0" * 32 for p in got[:n]]
    registered_at = np.array([dec_int(r, 8) for r in got[n:2 * n]], dtype=np.int64)
    per_mech = [dict(zip(own, got[2 * n + k * len(own):])) for k in range(count)]
    owned = got[-1] if owned_key else None
    hotkeys = [ss58(k) for k in keybytes]
    uid_of = {k: i for i, k in enumerate(keybytes)}

    # The chain burns or recycles miner incentive that lands on any hotkey of the subnet owner.
    owner_key = raw0["SubnetOwnerHotkey"]
    owner_uid = uid_of.get(owner_key) if owner_key else None
    owner_keys = [owned[p:p + 32] for p in range(compact(owned)[1], len(owned), 32)] if owned else []
    owner_uids = sorted({uid_of[k] for k in owner_keys + [owner_key] if k in uid_of})

    # Effective stake. Root stake and child keys only matter for hotkeys that can vote; under Null consensus that is all.
    mode = CONSENSUS_MODES.get(dec_int(raw0["SubnetEpochConsensus"], 1), "unknown")
    voters = [k for i, k in enumerate(keybytes) if permit[i] or i == owner_uid or mode == "null"]
    got = c.query([prefix("Axons") + nu + blake2_128_concat(k) for k in keybytes]
                  + [prefix(item) + blake2_128_concat(k) + nu for item in ("ParentKeys", "ChildKeys") for k in voters], at)
    axons, fam = [dec_axon(a) for a in got[:n]], got[n:]
    parents = {k: dec_family(b) for k, b in zip(voters, fam)}
    children = {k: dec_family(b) for k, b in zip(voters, fam[len(voters):])}
    # Delegation from a parent whose total stake is too small is stored but has no effect, except on the parent's own subnet.
    family = sorted(set(voters) | {p for rows in parents.values() for _, p in rows})
    outside = sorted(set(family) - set(keybytes))
    holders = keybytes + outside
    raters = [k for k in voters if permit[uid_of[k]] or uid_of[k] == owner_uid]
    # Null epochs leave old bonds alone, and the first Yuma epoch afterwards counts all of them, permit or not.
    bonded = keybytes if mode == "null" else raters

    def weight_rows(who: Sequence[bytes], item: str = "Weights") -> List[bytes]:
        return [prefix(item) + u16(x) + u16(uid_of[k]) for x in ids for k in who]

    got = c.query([prefix("ChildkeyThresholdSuspended") + blake2_128_concat(k) for k in family]
                  + [prefix("TotalHotkeyAlpha") + blake2_128_concat(k) + nu for k in holders]
                  + [prefix("TotalHotkeyAlpha") + blake2_128_concat(k) + u16(0) for k in family]
                  + weight_rows(raters) + weight_rows(bonded, "Bonds"), at)
    flags, got = got[:len(family)], got[len(family):]
    inert = {k for k, flag in zip(family, flags) if flag is not None and k != owner_key}
    parents = {k: [r for r in rows if r[1] not in inert] for k, rows in parents.items()}
    children = {k: [] if k in inert else rows for k, rows in children.items()}
    own_alpha = {k: dec_int(s, 8) / RAO for k, s in zip(holders, got)}
    own_root = {k: dec_int(s, 8) / RAO for k, s in zip(family, got[len(holders):])}
    rows = got[len(holders) + len(family):]
    rows, bond_rows = rows[:count * len(raters)], rows[count * len(raters):]
    tao_weight = dec_int(raw0["TaoWeight"], 8) / float(2 ** 64)
    alpha = np.array([own_alpha[k] for k in keybytes])
    root = np.zeros(n)
    stake = alpha.copy()
    for k in voters:
        i = uid_of[k]
        root[i] = own_root[k]
        stake[i] = inherit(own_alpha, parents, children, k) + tao_weight * inherit(own_root, parents, children, k)

    top = keybytes[int(np.argmax(stake))]
    if mode == "null" and top not in raters:           # the one validator that counts does not need a permit
        extra, old = c.query(weight_rows([top]), at), rows
        rows = [r for j in range(count) for r in old[j * len(raters):(j + 1) * len(raters)] + [extra[j]]]
        raters = raters + [top]

    def matrix(who: Sequence[bytes], raws: Sequence[Optional[bytes]]) -> np.ndarray:
        mat = np.zeros((n, n))
        for k, raw in zip(who, raws):
            uids, vals = dec_pairs(raw)
            ok = uids < n
            mat[uid_of[k], uids[ok]] = vals[ok]
        return mat

    mechs = []
    for k, r in enumerate(per_mech):
        W = matrix(raters, rows[k * len(raters):])
        W /= np.where(W.sum(1) > 0, W.sum(1), 1.0)[:, None]
        mechs.append(Mechanism(
            weights=W, last_update=fit(dec_vec(r["LastUpdate"], 8)).astype(np.int64), incentive=fit(dec_vec(r["Incentive"], 2)) / U16,
            consensus=fit(dec_vec(r["ConsensusByMechanism"], 2)) / U16 if count > 1 else consensus,
            bonds=matrix(bonded, bond_rows[k * len(bonded):])))
    split = dec_vec(raw0["MechanismEmissionSplit"], 2) / U16
    if len(split) != count:
        split = np.full(count, 1.0 / count)            # never set: the chain splits evenly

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
        alpha_steepness=(p("AlphaSigmoidSteepness", 2) + 32768) % 65536 - 32768, stake_threshold=dec_int(raw0["StakeThreshold"], 8) / RAO,
        mechanisms=count, weights_version=p("WeightsVersionKey", 8),
    )
    emission_split = [float(x) / 2.0 ** 64 for x in dec_vec(raw0["SubnetEmissionWeights"] or bytes.fromhex(DEFAULTS["SubnetEmissionWeights"]), 8)]
    first = mechs[0]
    m = Metagraph(netuid=netuid, block=block, hotkeys=hotkeys, stake=stake, incentive=first.incentive,
                  dividends=dividends, emission=emission, validator_trust=vtrust,
                  consensus=consensus, validator_permit=permit, active=active,
                  last_update=first.last_update, registered_at=registered_at, weights=first.weights,
                  axons=axons, alpha_stake=alpha, root_stake=root, tao_weight=tao_weight, bonds=first.bonds,
                  owner_uid=owner_uid, owner_uids=owner_uids, last_epoch=dec_int(raw0["LastEpochBlock"], 8),
                  pending_epoch=dec_int(raw0["PendingEpochAt"], 8) or None,
                  mechanisms=mechs if count > 1 else [], mechanism_split=split.tolist() if count > 1 else [],
                  params=params, network=c.network, source="chain", name=dec_name(raw0["SubnetIdentitiesV3"]),
                  emission_split=emission_split if len(emission_split) == 5 else None,
                  alpha_per_block=dec_int(raw0["SubnetAlphaOutEmission"], 8) / RAO)
    m.validate()
    return m


def params_at(client: Client, netuid: int, block_hash: str) -> Dict[str, Any]:
    """The parameters whose defaults 0.1.0 misread, as they were at one block. Old blocks need an archive node."""
    items = [("CommitRevealWeightsEnabled", 1), ("WeightsSetRateLimit", 8), ("MaxWeightsLimit", 2)]
    raw = client.query([prefix(i) + u16(netuid) for i, _ in items], block_hash)
    cr, rate, mx = (dec_param(i, b, w) for (i, w), b in zip(items, raw))
    return {"commit_reveal": bool(cr), "weights_rate_limit": rate, "max_weights_limit": mx}
