"""Permanent, verifiable snapshot archives on Arweave: keygen, build, push, verify.

``build`` and ``verify`` need only numpy and the standard library; ``keygen`` and ``push`` need the optional
``arweave`` extra. Nothing here is ever uploaded unless ``push`` is run without ``--dry-run``.
"""
from __future__ import annotations

import glob
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__, ans104
from .chain import ENDPOINTS, Client, RpcError, params_at
from .lint import lint
from .model import Metagraph

SCHEMA_VERSION = 1
UPLOAD_URL = "https://upload.ardrive.io"
GATEWAY = "https://turbo-gateway.com"
FREE_LIMIT = 107520               # bytes per item on the Turbo free tier
MAX_SNAPSHOT_GZ = 16 << 20        # download cap for one snapshot
MAX_SNAPSHOT_RAW = 64 << 20       # decompressed cap
MAX_MANIFEST = 8 << 20
MAX_NEURONS = 4096                # Bittensor's hard limit per subnet; bounds the dense n x n matrix
WORKERS = 6                       # parallel downloads in verify
TXID = re.compile(r"^[A-Za-z0-9_-]{43}$")
STATE_FILE = "push-state.json"
PUBLISHED = "manifest.published.json"
SAME_CHAIN = {"lite": "finney", "archive": "finney"}   # endpoint names that all serve the main network


class ArchiveError(RuntimeError):
    pass


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------ http ---
def http_get(url: str, cap: int) -> bytes:
    """GET with a hard cap on the body size."""
    req = urllib.request.Request(url, headers={"User-Agent": "subnetlint/" + __version__})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read(cap + 1)
    if len(body) > cap:
        raise ArchiveError("download from %s exceeds %d bytes" % (url, cap))
    return body


def fetch(gateway: str, tid: str, cap: int, tries: int = 3) -> bytes:
    """Raw bytes of one item. ``/raw/`` avoids the per-item redirect and DNS lookup that gateways add for browsers."""
    for attempt in range(tries):
        try:
            return http_get("%s/raw/%s" % (gateway.rstrip("/"), tid), cap)
        except OSError as ex:   # HTTPError and URLError included
            if attempt + 1 == tries or (isinstance(ex, urllib.error.HTTPError) and ex.code in (400, 404)):
                raise ArchiveError("cannot download %s from %s: %s" % (tid, gateway, ex))
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def http_post(url: str, body: bytes) -> bytes:
    req = urllib.request.Request(url, body, {"Content-Type": "application/octet-stream",
                                            "User-Agent": "subnetlint/" + __version__})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read(1 << 20)


def free_limit() -> int:
    try:
        return int(json.loads(http_get(UPLOAD_URL + "/info", 1 << 20))["freeUploadLimitBytes"])
    except Exception:
        return FREE_LIMIT


# ------------------------------------------------------------- snapshots ---
def load_snapshot_bytes(raw: bytes) -> Metagraph:
    """Decode untrusted snapshot bytes: bounded gunzip, plain JSON, size-checked."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        text = d.decompress(raw, MAX_SNAPSHOT_RAW)
    except zlib.error as ex:
        raise ArchiveError("not a valid gzip file: %s" % ex)
    if d.unconsumed_tail:
        raise ArchiveError("snapshot expands beyond %d bytes" % MAX_SNAPSHOT_RAW)
    try:
        obj = json.loads(text.decode())
        if len(obj["hotkeys"]) > MAX_NEURONS:
            raise ArchiveError("snapshot has more than %d neurons" % MAX_NEURONS)
        return Metagraph.from_dict(obj)
    except ArchiveError:
        raise
    except Exception as ex:
        raise ArchiveError("invalid snapshot: %s" % ex)


PARAM_TYPES = {"commit_reveal": bool, "weights_rate_limit": int, "max_weights_limit": int}


def apply_params(m: Metagraph, over: Any) -> None:
    """Apply parameter values that were read again from the chain and recorded in the manifest."""
    if not isinstance(over, dict) or any(type(v) is not PARAM_TYPES.get(k) for k, v in over.items()):
        raise ArchiveError("invalid chain_params in manifest")
    for k, v in over.items():
        setattr(m.params, k, v)


def recheck_params(items: Sequence[Tuple[int, int]], hashes: Dict[int, str]) -> List[Dict[str, Any]]:
    """Parameters for each (netuid, block), read from an archive node at that block."""
    client = Client("archive")
    return [polite_params(client, n, hashes[b]) for n, b in items]


def polite_params(client: Client, netuid: int, block_hash: str, pause: float = 1.0, tries: int = 12) -> Dict[str, Any]:
    """``params_at`` at a pace a public archive node accepts: one read at a time, and a long wait if it says slow down."""
    for attempt in range(tries):
        time.sleep(pause)
        try:
            return params_at(client, netuid, block_hash)
        except RpcError as ex:
            if attempt + 1 == tries or not re.search(r"rate limit|429", str(ex)):
                raise
            print("archive node asks for a pause; waiting 60 s", file=sys.stderr)
            time.sleep(60)
    raise AssertionError("unreachable")


def summarize(m: Metagraph) -> Dict[str, Any]:
    r = lint(m)
    return {"score": r.score, "grade": r.grade,
            "findings": sorted([f.code, f.severity] for f in r.findings)}


# ---------------------------------------------------------------- keygen ---
def cmd_keygen(args) -> int:
    jwk = ans104.generate_jwk()
    try:
        fd = os.open(args.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ArchiveError("%s already exists; refusing to overwrite" % args.keyfile)
    with os.fdopen(fd, "w") as fh:
        json.dump(jwk, fh)
    print(ans104.address(jwk))
    return 0


# ----------------------------------------------------------------- build ---
def block_hashes(client: Client, blocks: Sequence[int], chunk: int = 200) -> Dict[int, str]:
    """Hashes for many blocks; the node accepts a list, so this is one call per ``chunk`` blocks."""
    todo, out = sorted(set(blocks)), {}
    for i in range(0, len(todo), chunk):
        part = todo[i:i + chunk]
        got = client.call("chain_getBlockHash", [part])
        if not isinstance(got, list) or len(got) != len(part):
            raise ArchiveError("node did not return one hash per block")
        out.update(zip(part, got))
    missing = [b for b in todo if not out[b]]
    if missing:
        raise ArchiveError("node returned no hash for block %d" % missing[0])
    return out


def cmd_build(args) -> int:
    files = sorted(glob.glob(os.path.join(args.snapdir, "*.json.gz")))
    if not files:
        raise ArchiveError("no *.json.gz snapshots in %s" % args.snapdir)
    items = []
    for p in files:
        raw = open(p, "rb").read()
        items.append((load_snapshot_bytes(raw), raw))
    nets = {SAME_CHAIN.get(m.network, m.network) for m, _ in items}
    if len(nets) != 1:
        raise ArchiveError("snapshots come from different networks: %s" % sorted(nets))
    network = nets.pop()
    client = None
    if not args.offline:
        node = args.network or network
        if node not in ENDPOINTS and not node.startswith("http"):
            raise ArchiveError("snapshot network is %r; give --network URL or use --offline" % node)
        client = Client(node)
    hashes = block_hashes(client, [m.block for m, _ in items]) if client else {}
    items.sort(key=lambda t: (t[0].netuid, t[0].block))
    over: List[Optional[Dict[str, Any]]] = [None] * len(items)
    if args.recheck_params:
        if not client:
            raise ArchiveError("--recheck-params needs the chain; drop --offline")
        over = list(recheck_params([(m.netuid, m.block) for m, _ in items], hashes))
    os.makedirs(args.out, exist_ok=True)
    entries = []
    for (m, raw), fixed in zip(items, over):
        name = "sn%d-b%d.json.gz" % (m.netuid, m.block)
        with open(os.path.join(args.out, name), "wb") as fh:
            fh.write(raw)
        e = {"netuid": m.netuid, "block": m.block, "block_hash": hashes.get(m.block),
             "file": name, "size": len(raw), "sha256": sha256(raw)}
        if fixed is not None:
            apply_params(m, fixed)
            e["chain_params"] = fixed
        e.update(summarize(m))
        entries.append(e)
        print("sn%-3d block %d  score %d %s" % (m.netuid, m.block, e["score"], e["grade"]), file=sys.stderr)
    blocks = [e["block"] for e in entries]
    manifest = {"schema_version": SCHEMA_VERSION, "tool_version": __version__, "network": network,
                "subnets": len(entries), "block_min": min(blocks), "block_max": max(blocks), "entries": entries}
    with open(os.path.join(args.out, "manifest.json"), "wb") as fh:
        fh.write(canonical(manifest) + b"\n")
    print("wrote %d snapshots and manifest.json to %s" % (len(entries), args.out), file=sys.stderr)
    return 0


# ------------------------------------------------------------------ push ---
def _tags(content_type: str, network: str, **extra: Any) -> List[Tuple[str, str]]:
    t = [("Content-Type", content_type), ("App-Name", "subnetlint"), ("App-Version", __version__),
         ("Network", network)]
    return t + [(k, str(v)) for k, v in extra.items()]


def _read_json(path: str) -> Any:
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode())


def _save_state(path: str, state: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, sort_keys=True, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _post(raw: bytes, expect_id: str) -> None:
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            res = json.loads(http_post(UPLOAD_URL + "/v1/tx", raw).decode())
            if res.get("id") != expect_id:
                raise ArchiveError("service returned id %r, expected %s" % (res.get("id"), expect_id))
            return
        except ArchiveError:
            raise
        except urllib.error.HTTPError as ex:
            if ex.code < 500:
                raise ArchiveError("upload rejected: HTTP %d %s" % (ex.code, ex.read(300).decode("replace")))
            last = ex
        except Exception as ex:
            last = ex
        time.sleep(2 ** (attempt + 1))
    raise ArchiveError("upload failed: %s" % last)


def cmd_push(args) -> int:
    mpath = os.path.join(args.outdir, "manifest.json")
    manifest = _read_json(mpath)
    network = manifest["network"]
    try:
        jwk = _read_json(args.key)
        ans104.owner_bytes(jwk)
    except (OSError, ValueError, KeyError) as ex:
        raise ArchiveError("cannot use key file %s: %s" % (args.key, ex))
    limit = free_limit()
    todo = []
    for e in manifest["entries"]:
        data = open(os.path.join(args.outdir, e["file"]), "rb").read()
        if sha256(data) != e["sha256"] or len(data) != e["size"]:
            raise ArchiveError("%s does not match manifest.json; run build again" % e["file"])
        tags = _tags("application/gzip", network, Netuid=e["netuid"], Block=e["block"])
        todo.append((e, data, tags))
    # Refuse before any upload if anything would exceed the free limit (the manifest is checked with 43-char ids).
    probe = dict(manifest, entries=[dict(e, id="A" * 43) for e in manifest["entries"]])
    mtags = _tags("application/json", network, Type="manifest")
    sizes = [(e["file"], ans104.item_size(t, len(d))) for e, d, t in todo]
    sizes.append(("manifest", ans104.item_size(mtags, len(canonical(probe)) + 1)))
    for name, size in sizes:
        if size > limit:
            raise ArchiveError("%s would be %d bytes, over the free upload limit of %d; paid uploads are not supported"
                               % (name, size, limit))
    spath = os.path.join(args.outdir, STATE_FILE)
    addr = ans104.address(jwk)
    state = _read_json(spath) if os.path.exists(spath) else {"address": addr, "items": {}}
    if state.get("address") != addr:
        raise ArchiveError("%s belongs to another key; remove it to start over" % spath)
    for e, data, tags in todo:
        if e["file"] in state["items"]:
            print("skip   %s (already uploaded as %s)" % (e["file"], state["items"][e["file"]]))
            continue
        iid, raw = ans104.sign_item(jwk, data, tags)
        if args.dry_run:
            print("dry-run %s  %d bytes  id %s" % (e["file"], len(raw), iid))
            continue
        _post(raw, iid)
        state["items"][e["file"]] = iid
        _save_state(spath, state)
        print("sent   %s  %s" % (e["file"], iid))
    final = dict(manifest, entries=[dict(e, id=state["items"].get(e["file"], "A" * 43)) for e in manifest["entries"]])
    old = state.get("manifest_id")
    if old and not args.dry_run:
        published = _read_json(os.path.join(args.outdir, PUBLISHED))
        prev = published.pop("supersedes", None)
        if published == final:
            print("manifest already uploaded: %s" % old)
            return 0
        final["supersedes"] = old
        mtags = mtags + [("Supersedes", old)]
        print("replacing manifest %s%s" % (old, " (which replaced %s)" % prev if prev else ""))
    body = canonical(final) + b"\n"
    mid, raw = ans104.sign_item(jwk, body, mtags)
    if args.dry_run:
        print("dry-run manifest  %d bytes (nothing uploaded)" % len(raw))
        return 0
    _post(raw, mid)
    state["manifest_id"] = mid
    _save_state(spath, state)
    with open(os.path.join(args.outdir, PUBLISHED), "wb") as fh:
        fh.write(body)
    print("manifest id: %s" % mid)
    return 0


# ---------------------------------------------------------------- verify ---
def load_manifest(ref: str, gateway: str) -> Dict[str, Any]:
    if os.path.isfile(ref):
        raw = open(ref, "rb").read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ArchiveError("manifest file is too large")
    elif TXID.match(ref):
        raw = fetch(gateway, ref, MAX_MANIFEST)
    else:
        raise ArchiveError("%r is neither a file nor a 43-character transaction id" % ref)
    try:
        m = json.loads(raw.decode())
        if m["schema_version"] != SCHEMA_VERSION or not isinstance(m["entries"], list):
            raise ValueError("unsupported schema")
        return m
    except Exception as ex:
        raise ArchiveError("invalid manifest: %s" % ex)


def check_entry(e: Dict[str, Any], gateway: str, hashes: Optional[Dict[int, str]] = None,
                params: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return a list of problems (empty means the entry verifies)."""
    tid = e.get("id")
    if not isinstance(tid, str) or not TXID.match(tid):
        return ["missing item id"]
    try:
        raw = fetch(gateway, tid, min(int(e["size"]), MAX_SNAPSHOT_GZ) + 1)
    except Exception as ex:
        return ["item not downloadable: %s" % ex]
    if len(raw) != e["size"]:
        return ["size %d, manifest says %d" % (len(raw), e["size"])]
    if sha256(raw) != e["sha256"]:
        return ["sha256 differs from manifest"]
    try:
        m = load_snapshot_bytes(raw)
    except ArchiveError as ex:
        return [str(ex)]
    problems = []
    if e.get("chain_params") is not None:
        apply_params(m, e["chain_params"])
        if params is not None and params != e["chain_params"]:
            problems.append("parameters differ: node %s, manifest %s" % (params, e["chain_params"]))
    if (m.netuid, m.block) != (e["netuid"], e["block"]):
        problems.append("snapshot is netuid %d block %d" % (m.netuid, m.block))
    got = summarize(m)
    for k in ("score", "grade", "findings"):
        if got[k] != e.get(k):
            problems.append("%s differs: re-lint %s, manifest %s" % (k, got[k], e.get(k)))
    if hashes is not None and hashes.get(e["block"]) != e.get("block_hash"):
        problems.append("block hash differs: node %s, manifest %s" % (hashes.get(e["block"]), e.get("block_hash")))
    return problems


def cmd_verify(args) -> int:
    man = load_manifest(args.manifest, args.gateway)
    entries = [e for e in man["entries"] if not args.netuid or e.get("netuid") in args.netuid]
    if args.netuid:
        for n in set(args.netuid) - {e.get("netuid") for e in entries}:
            print("SN%-3d FAIL  not in manifest" % n)
        missing_req = len(set(args.netuid) - {e.get("netuid") for e in entries})
    else:
        missing_req = 0
    hashes = None
    if args.check_chain:
        blocks = [e["block"] for e in entries if isinstance(e.get("block"), int)]
        hashes = block_hashes(Client(args.network or man.get("network", "finney")), blocks)
    bad = missing_req
    fresh: Dict[Any, Dict[str, Any]] = {}
    if args.check_params:
        ac = Client("archive")
        ah = block_hashes(ac, [e["block"] for e in entries])
        fresh = {e.get("id"): polite_params(ac, e["netuid"], ah[e["block"]]) for e in entries}

    def run(e: Dict[str, Any]) -> List[str]:
        try:
            return check_entry(e, args.gateway, hashes, fresh.get(e.get("id")))
        except Exception as ex:  # malformed entry
            return ["bad entry: %s" % ex]

    with ThreadPoolExecutor(WORKERS) as pool:
        for e, probs in zip(entries, pool.map(run, entries)):
            bad += bool(probs)
            print("SN%-3s block %s  %s" % (e.get("netuid"), e.get("block"),
                                           "ok  score %s %s" % (e.get("score"), e.get("grade")) if not probs
                                           else "FAIL  " + "; ".join(probs)), flush=True)
    print("%d of %d verified, %d failed" % (len(entries) - (bad - missing_req), len(entries) + missing_req, bad))
    return 1 if bad else 0


# ---------------------------------------------------------------- parser ---
def add_parser(sub) -> None:
    p = sub.add_parser("archive", help="store snapshots permanently on Arweave and verify them")
    a = p.add_subparsers(dest="archive_cmd", required=True)
    s = a.add_parser("keygen", help="create a 4096-bit Arweave key file (mode 600)")
    s.add_argument("keyfile")
    s.set_defaults(fn=cmd_keygen)
    s = a.add_parser("build", help="lint snapshots and write manifest.json")
    s.add_argument("snapdir")
    s.add_argument("-o", "--out", required=True)
    s.add_argument("--offline", action="store_true", help="do not look up block hashes (recorded as null)")
    s.add_argument("--recheck-params", action="store_true",
                   help="read commit-reveal, rate limit and max weight again from an archive node at each block")
    s.add_argument("--network", help="node for block hashes (default: the snapshots' network)")
    s.set_defaults(fn=cmd_build)
    s = a.add_parser("push", help="upload to Turbo's free tier (never paid)")
    s.add_argument("outdir")
    s.add_argument("--key", required=True)
    s.add_argument("--dry-run", action="store_true", help="sign and check sizes, upload nothing")
    s.set_defaults(fn=cmd_push)
    s = a.add_parser("verify", help="download, re-lint and compare against a manifest (no key needed)")
    s.add_argument("manifest", type=str.strip, help="transaction id or local manifest file")
    s.add_argument("--netuid", type=int, action="append")
    s.add_argument("--gateway", default=GATEWAY)
    s.add_argument("--check-chain", action="store_true", help="also compare block hashes with a public node")
    s.add_argument("--check-params", action="store_true",
                   help="also read the recorded parameters again from an archive node")
    s.add_argument("--network")
    s.set_defaults(fn=cmd_verify)
