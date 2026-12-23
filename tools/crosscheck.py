"""Check a subnetlint survey against numbers computed another way.

    subnetlint survey --block 9785384 --json survey.json
    python tools/crosscheck.py survey.json

This program imports nothing from subnetlint. Where subnetlint builds storage keys by hand and decodes fixed layouts, this one
asks the runtime for its own ``get_metagraph`` and ``get_subnet_emission_weights_v2`` and decodes the answers with the type
description that the chain publishes (its metadata). It then recomputes the figures behind the main findings and lists every
subnet on which the two disagree. Needs numpy and a node that still has the state of the survey's block. About 20 requests per
subnet, so a whole survey takes a while.
"""
import argparse
import hashlib
import http.client
import json
import struct
import sys
import time
from urllib.parse import urlsplit

import numpy as np

ARCHIVE = "https://archive.chain.opentensor.ai:443"


# ------------------------------------------------------------------ node ---
class Node:
    def __init__(self, url):
        self.url, self.con = urlsplit(url), None

    def __call__(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        for attempt in range(10):
            try:
                if self.con is None:
                    kind = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
                    self.con = kind(self.url.hostname, self.url.port, timeout=90)
                self.con.request("POST", self.url.path or "/", body, {"Content-Type": "application/json"})
                answer = self.con.getresponse()
                text = answer.read()
                if answer.status == 200:
                    got = json.loads(text)
                    if "error" not in got:
                        return got["result"]
                    if "limit" not in str(got["error"]).lower():
                        raise SystemExit("%s: %s" % (method, got["error"]))
            except (OSError, http.client.HTTPException, ValueError):
                pass
            self.con = None
            time.sleep(min(60, 2 ** attempt))
        raise SystemExit("%s: no answer from %s" % (method, self.url.hostname))


# ----------------------------------------------------------------- SCALE ---
class Reader:
    def __init__(self, data, pos=0):
        self.data, self.pos = data, pos

    def take(self, n):
        out = self.data[self.pos:self.pos + n]
        if len(out) != n:
            raise EOFError("data ends early")
        self.pos += n
        return out

    def uint(self, n):
        return int.from_bytes(self.take(n), "little")

    def compact(self):
        first = self.data[self.pos]
        if first & 3 < 3:
            return self.uint(1 << (first & 3)) >> 2
        self.pos += 1
        return self.uint((first >> 2) + 4)

    def text(self):
        return self.take(self.compact()).decode()

    def many(self, item):
        return [item() for _ in range(self.compact())]

    def maybe(self, item):
        return item() if self.uint(1) else None


class Types:
    """The type registry, storage and runtime calls described by version 15 of the chain's metadata."""

    PRIMITIVE = {3: 1, 4: 2, 5: 4, 6: 8, 7: 16, 8: 32, 9: 1, 10: 2, 11: 4, 12: 8, 13: 16, 14: 32}

    def __init__(self, raw):
        r = Reader(raw)
        if r.take(4) != b"meta" or r.uint(1) != 15:
            raise SystemExit("this node does not offer metadata version 15")
        self.types = dict(self._type(r) for _ in range(r.compact()))
        self.storage, self.unset, self.calls = {}, {}, {}
        for _ in range(r.compact()):
            self._pallet(r)
        r.uint(1), [r.compact() for _ in range(4)], r.many(lambda: (r.text(), r.compact(), r.compact())), r.compact()     # extrinsics
        for _ in range(r.compact()):
            api = r.text()
            for _ in range(r.compact()):
                name = r.text()
                r.many(lambda: (r.text(), r.compact()))
                self.calls[api + "_" + name] = r.compact()
                r.many(r.text)
            r.many(r.text)

    def _field(self, r):
        name, kind = r.maybe(r.text), r.compact()
        r.maybe(r.text), r.many(r.text)
        return name, kind

    def _variant(self, r):
        name, fields, index = r.text(), r.many(lambda: self._field(r)), r.uint(1)
        r.many(r.text)
        return index, (name, fields)

    def _type(self, r):
        number, path = r.compact(), r.many(r.text)
        r.many(lambda: (r.text(), r.maybe(r.compact)))
        kind = r.uint(1)
        body = [lambda: r.many(lambda: self._field(r)), lambda: dict(r.many(lambda: self._variant(r))), r.compact,
                lambda: (r.uint(4), r.compact()), lambda: r.many(r.compact), lambda: r.uint(1), r.compact,
                lambda: (r.compact(), r.compact())][kind]()
        r.many(r.text)
        return number, (path, kind, body)

    def _pallet(self, r):
        pallet = r.text()

        def entry():
            name, modifier = r.text(), r.uint(1)
            if r.uint(1):
                r.many(lambda: r.uint(1)), r.compact()
            self.storage[pallet, name], optional = r.compact(), modifier == 0
            default = r.take(r.compact())
            self.unset[pallet, name] = None if optional else default         # what the runtime reads where nothing is stored
            r.many(r.text)

        r.maybe(lambda: (r.text(), r.many(entry)))
        r.maybe(r.compact), r.maybe(r.compact)
        r.many(lambda: (r.text(), r.compact(), r.take(r.compact()), r.many(r.text)))
        r.maybe(r.compact), r.uint(1), r.many(r.text)

    def decode(self, number, r):
        path, kind, body = self.types[number]
        if kind == 0:                                               # struct; one field is passed through
            if len(body) == 1:
                return self.decode(body[0][1], r)
            if body and body[0][0]:
                return {name: self.decode(t, r) for name, t in body}
            return tuple(self.decode(t, r) for _, t in body)
        if kind == 1:                                               # enum
            name, fields = body[r.uint(1)]
            if path == ["Option"]:
                return self.decode(fields[0][1], r) if fields else None
            return (name, [self.decode(t, r) for _, t in fields]) if fields else name
        if kind in (2, 3):                                          # list, array
            count, inner = (r.compact(), body) if kind == 2 else body
            return r.take(count) if self.types[inner][1:] == (5, 3) else [self.decode(inner, r) for _ in range(count)]
        if kind == 4:
            return tuple(self.decode(t, r) for t in body)
        if kind == 5:
            return bool(r.uint(1)) if body == 0 else r.text() if body == 2 else int.from_bytes(r.take(self.PRIMITIVE[body]), "little", signed=body >= 9)
        if kind == 6:
            return r.compact()
        raise ValueError("type %d is not needed here" % number)


# ---------------------------------------------------------- storage keys ---
P1, P2, P3, P4, P5 = 0x9E3779B185EBCA87, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9, 0x85EBCA77C2B2AE63, 0x27D4EB2F165667C5
MASK = 2 ** 64 - 1


def _left(x, r):
    return (x << r | x >> 64 - r) & MASK


def xxh64_short(data, seed):
    """XXH64 of less than 32 bytes, which is all that is hashed here."""
    assert len(data) < 32
    h, i = seed + P5 + len(data) & MASK, 0
    while i + 8 <= len(data):
        k = _left(int.from_bytes(data[i:i + 8], "little") * P2 & MASK, 31) * P1 & MASK
        h, i = _left(h ^ k, 27) * P1 + P4 & MASK, i + 8
    if i + 4 <= len(data):
        h, i = _left(h ^ int.from_bytes(data[i:i + 4], "little") * P1 & MASK, 23) * P2 + P3 & MASK, i + 4
    for byte in data[i:]:
        h = _left(h ^ byte * P5 & MASK, 11) * P1 & MASK
    h = (h ^ h >> 33) * P2 & MASK
    h = (h ^ h >> 29) * P3 & MASK
    return h ^ h >> 32


def twox(data, size):
    return b"".join(xxh64_short(data, k).to_bytes(8, "little") for k in range(size))


def key(item, *parts):
    return "0x" + (twox(b"SubtensorModule", 2) + twox(item.encode(), 2) + b"".join(parts)).hex()


# --------------------------------------------------------------- reading ---
class Chain:
    def __init__(self, node, block):
        self.node, self.at, self.block = node, node("chain_getBlockHash", block), block
        raw = Reader(bytes.fromhex(node("state_call", "Metadata_metadata_at_version", "0x0f000000", self.at)[2:]))
        raw.uint(1), raw.compact()
        self.types = Types(raw.data[raw.pos:])

    def call(self, name, netuid):
        raw = Reader(bytes.fromhex(self.node("state_call", "SubnetInfoRuntimeApi_" + name, "0x" + struct.pack("<H", netuid).hex(), self.at)[2:]))
        return self.types.decode(self.types.calls["SubnetInfoRuntimeApi_" + name], raw)

    def value(self, item, *parts):
        return self._value(item, self.node("state_getStorage", key(item, *parts), self.at))

    def _value(self, item, raw):
        raw = self.types.unset["SubtensorModule", item] if raw is None else bytes.fromhex(raw[2:])
        return None if raw is None else self.types.decode(self.types.storage["SubtensorModule", item], Reader(raw))

    def rows(self, item, keys):
        got = dict(self.node("state_queryStorageAt", keys, self.at)[0]["changes"])
        return [self._value(item, got[k]) or [] for k in keys]


def measure(chain, netuid):
    """The figures behind the main findings, from the chain's own view of the subnet."""
    nu, g = struct.pack("<H", netuid), chain.call("get_metagraph", netuid)
    n, keys, permit = len(g["hotkeys"]), g["hotkeys"], np.array(g["validator_permit"], bool)
    stake, registered = np.array(g["total_stake"], float), np.array(g["block_at_registration"])
    null = chain.value("SubnetEpochConsensus", nu) == "Null"

    def full(a):
        return np.array(list(a or []) + [0] * n)[:n]

    hashed = twox(nu, 1) + nu
    count = chain.value("MechanismCountCurrent", hashed) or 1
    index = [struct.pack("<H", netuid + 4096 * k) for k in range(count)]
    split = chain.value("MechanismEmissionSplit", hashed) if count > 1 else None
    split = np.array(split) / 65535 if split else np.full(count, 1 / count)
    incentive = sum(s * full(chain.value("Incentive", i)) / 65535 for s, i in zip(split, index))
    voted = np.any([full(chain.value("LastUpdate", i)) > registered for i in index], axis=0)

    owner = chain.value("SubnetOwnerHotkey", nu)
    cold = g["owner_coldkey"]
    owned = set(chain.value("OwnedHotkeys", hashlib.blake2b(cold, digest_size=16).digest() + cold) or []) | {owner}
    owners = np.array([k in owned for k in keys])
    who = [i for i in range(n) if permit[i]]
    weights = np.zeros((n, n))
    for i, row in zip(who, chain.rows("Weights", [key("Weights", nu, struct.pack("<H", i)) for i in who])):
        for j, w in row:
            if j < n:
                weights[i, j] = w
    voted |= weights.any(axis=1)

    miner = (~permit | ((incentive > 0) & ~voted)) & ~owners
    judge = permit & ~miner & ~(owners & ~voted)
    total, paid = incentive.sum(), incentive[miner]
    mature = miner & (chain.block - registered >= g["immunity_period"])
    e = chain.call("get_subnet_emission_weights_v2", netuid)
    part = {k: e[k] / 2.0 ** 64 for k in ("burn", "recycle", "miner")}
    withheld = incentive[owners].sum() / total if total else 0.0
    out = {"null": null, "earners": int((paid > 0).sum()), "withheld": withheld, "to_miners": part["miner"] * (1 - withheld),
           "burned": part["burn"] + part["recycle"], "elsewhere": sum(x for _, x in e["gamma_shares"]) / 2.0 ** 64,
           "dead": float((incentive[mature] == 0).mean()) if mature.any() else None,
           "top_miner": paid.max() / paid.sum() if len(paid) and paid.sum() else None,
           "top_validator": stake[judge].max() / stake[judge].sum() if not null and stake[judge].sum() else None}
    if not null and count == 1:
        out["identical"] = identical(weights, stake, judge)
        cutoff = max(1, chain.value("ActivityCutoffFactorMilli", nu) * g["tempo"] // 1000)
        silent = judge & voted & (chain.block - full(chain.value("LastUpdate", nu)) > cutoff)
        out["silent"] = stake[silent].sum() / stake[judge].sum() if stake[judge].sum() else 0.0
    return out


def identical(weights, stake, judge):
    """The largest share of validator stake held by a group in which every pair of weight rows has a cosine of 0.999 or more."""
    who = [i for i in np.flatnonzero(judge) if (weights[i] > 0).sum() >= 3]
    if len(who) < 2:
        return 0.0
    unit = weights[who] / np.linalg.norm(weights[who], axis=1)[:, None]
    alike, share, best = unit @ unit.T >= 0.999, stake[who] / stake[judge].sum(), 0.0
    for a in range(len(who)):
        group = [a]
        for b in np.argsort(-share):
            if b != a and alike[b, group].all():
                group.append(b)
        if len(group) > 1:
            best = max(best, share[group].sum())
    return float(best)


def differences(mine, report):
    """What the survey says about one subnet, against ``measure``."""
    m, high = report["metrics"], {f["code"] for f in report["findings"] if f["severity"] == "high"}
    pairs = [("top_validator", "validator_stake_top1"), ("withheld", "incentive_withheld"), ("top_miner", "miner_incentive_top1"),
             ("dead", "dead_miner_share"), ("to_miners", "emission_to_miners"), ("burned", "emission_burned"), ("elsewhere", "emission_elsewhere"),
             ("earners", "miners_earning")]
    out = ["%s: %s here, %s in the survey" % (a, mine[a], m.get(b)) for a, b in pairs if abs((mine[a] or 0) - (m.get(b) or 0)) > 0.002]
    if abs(mine.get("silent", 0.0) - (m.get("stale_stake_share") or 0)) > 0.002 and "silent" in mine:
        out.append("silent validators: %.3f of stake here, %s in the survey" % (mine["silent"], m.get("stale_stake_share")))
    if mine["null"] != any(f["code"] == "SL105" for f in report["findings"]):
        out.append("Null consensus: %s here" % mine["null"])
    if "identical" in mine and (mine["identical"] >= 1 / 3) != ("SL301" in high):
        out.append("identical weights: %.3f of stake here, SL301 high: %s" % (mine["identical"], "SL301" in high))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("survey", help="output of: subnetlint survey --json FILE")
    p.add_argument("--node", default=ARCHIVE, help="HTTP(S) URL of an archive node")
    p.add_argument("--netuids", help="only these, separated by commas")
    args = p.parse_args()
    assert twox(b"System", 2).hex() == "26aa394eea5630e07c48ae0c9558cef7"            # a published constant
    with open(args.survey) as fh:
        reports = {r["netuid"]: r for r in json.load(fh)}
    wanted = [int(x) for x in args.netuids.split(",")] if args.netuids else sorted(reports)
    node, chain, wrong = Node(args.node), None, 0
    for netuid in wanted:
        r = reports[netuid]
        if chain is None or chain.block != r["block"]:
            chain = Chain(node, r["block"])
        diff = differences(measure(chain, netuid), r)
        wrong += bool(diff)
        print("subnet %-3d %s" % (netuid, "; ".join(diff) or "agrees"), flush=True)
    print("%d subnets compared, %d differ" % (len(wanted), wrong))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
