import gzip
import json
import os
import stat

import pytest

from subnetlint import ans104, archive
from subnetlint.cli import main
from subnetlint.model import save_snapshot
from subnetlint.sim import synthetic

crypto = pytest.importorskip("cryptography")


@pytest.fixture(scope="module")
def keyfile(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("k") / "key.json")
    assert main(["archive", "keygen", p]) == 0
    return p


@pytest.fixture
def snaps(tmp_path):
    d = tmp_path / "snaps"
    d.mkdir()
    for i, sc in enumerate([["whale"], ["clones"], []]):
        m = synthetic(seed=i, scenarios=sc or ["healthy"])
        m.netuid, m.block = 10 + i, 1000 + i
        m.network = "finney"
        save_snapshot(m, str(d / ("x%d.json.gz" % i)))
    return str(d)


def build(snaps, out):
    assert main(["archive", "build", snaps, "-o", out, "--offline"]) == 0
    return out


class Net:
    """In-memory stand-in for the upload service and the gateway."""

    def __init__(self, monkeypatch, fail_on_post=None):
        self.store, self.posts, self.fail_on_post = {}, 0, fail_on_post
        monkeypatch.setattr(archive, "http_post", self.post)
        monkeypatch.setattr(archive, "http_get", self.get)

    def post(self, url, body):
        self.posts += 1
        if self.posts == self.fail_on_post:
            raise KeyboardInterrupt
        assert ans104.verify_item(body)
        it = ans104.parse_item(body)
        self.store[it["id"]] = it["data"]
        self.tags = getattr(self, "tags", {})
        self.tags[it["id"]] = dict(it["tags"])
        return json.dumps({"id": it["id"]}).encode()

    def get(self, url, cap):
        if url.endswith("/info"):
            return b'{"freeUploadLimitBytes": 107520}'
        tid = url.rsplit("/", 1)[1]
        if tid not in self.store:
            raise archive.ArchiveError("404")
        if len(self.store[tid]) > cap:
            raise archive.ArchiveError("too big")
        return self.store[tid]


def test_keygen(tmp_path, capsys):
    p = str(tmp_path / "k.json")
    assert main(["archive", "keygen", p]) == 0
    out = capsys.readouterr().out.strip()
    assert len(out) == 43 and stat.S_IMODE(os.stat(p).st_mode) == 0o600
    jwk = json.load(open(p))
    assert ans104.address(jwk) == out and len(ans104.b64url_decode(jwk["n"])) == 512
    before = open(p).read()
    assert main(["archive", "keygen", p]) == 1
    assert open(p).read() == before


def test_build_is_deterministic(snaps, tmp_path):
    a, b = build(snaps, str(tmp_path / "a")), build(snaps, str(tmp_path / "b"))
    ma, mb = open(a + "/manifest.json", "rb").read(), open(b + "/manifest.json", "rb").read()
    assert ma == mb and b" " not in ma.rstrip(b"\n")
    m = json.loads(ma)
    assert m["schema_version"] == 1 and m["subnets"] == 3 and (m["block_min"], m["block_max"]) == (1000, 1002)
    e = m["entries"][0]
    assert e["block_hash"] is None and len(e["sha256"]) == 64 and e["findings"] == sorted(e["findings"])
    assert e["size"] == os.path.getsize(os.path.join(a, e["file"]))


def publish(tmp_path, snaps, keyfile, net):
    out = build(snaps, str(tmp_path / "out"))
    assert main(["archive", "push", out, "--key", keyfile]) == 0
    return out, json.load(open(out + "/push-state.json"))


def test_push_then_verify_ok_and_tags(tmp_path, snaps, keyfile, monkeypatch, capsys):
    net = Net(monkeypatch)
    out, state = publish(tmp_path, snaps, keyfile, net)
    assert net.posts == 4 and out and state["manifest_id"] in net.store
    printed = capsys.readouterr().out
    assert state["manifest_id"] in printed
    t = net.tags[state["items"]["sn10-b1000.json.gz"]]
    assert t["Content-Type"] == "application/gzip" and t["App-Name"] == "subnetlint" and t["Netuid"] == "10"
    assert "Content-Encoding" not in t
    assert main(["archive", "verify", state["manifest_id"]]) == 0
    assert "3 of 3 verified" in capsys.readouterr().out
    assert main(["archive", "verify", state["manifest_id"], "--netuid", "11"]) == 0
    assert main(["archive", "verify", out + "/manifest.published.json"]) == 0


def test_an_id_may_start_with_a_dash(monkeypatch):
    tid, seen = "-" + "a" * 42, []
    monkeypatch.setattr(archive, "cmd_verify", lambda args: seen.append(args.manifest) or 0)
    assert main(["archive", "verify", tid, "--netuid", "11"]) == 0
    assert seen == [tid]


def test_verify_detects_flipped_byte(tmp_path, snaps, keyfile, monkeypatch, capsys):
    net = Net(monkeypatch)
    _, state = publish(tmp_path, snaps, keyfile, net)
    tid = state["items"]["sn11-b1001.json.gz"]
    b = bytearray(net.store[tid])
    b[len(b) // 2] ^= 1
    net.store[tid] = bytes(b)
    assert main(["archive", "verify", state["manifest_id"]]) == 1
    assert "sha256 differs" in capsys.readouterr().out


def test_verify_detects_changed_finding(tmp_path, snaps, keyfile, monkeypatch, capsys):
    net = Net(monkeypatch)
    out, _ = publish(tmp_path, snaps, keyfile, net)
    p = out + "/manifest.published.json"
    m = json.load(open(p))
    m["entries"][0]["findings"].append(["SL999", "high"])
    json.dump(m, open(p, "w"))
    assert main(["archive", "verify", p]) == 1
    assert "findings differs" in capsys.readouterr().out
    m["entries"][0]["findings"].pop()
    m["entries"][0]["score"] += 1
    json.dump(m, open(p, "w"))
    assert main(["archive", "verify", p]) == 1


def test_verify_detects_missing_item(tmp_path, snaps, keyfile, monkeypatch, capsys):
    net = Net(monkeypatch)
    _, state = publish(tmp_path, snaps, keyfile, net)
    del net.store[state["items"]["sn12-b1002.json.gz"]]
    assert main(["archive", "verify", state["manifest_id"]]) == 1
    assert "not downloadable" in capsys.readouterr().out


def test_unpublished_manifest_fails(tmp_path, snaps, monkeypatch):
    Net(monkeypatch)
    out = build(snaps, str(tmp_path / "o"))
    assert main(["archive", "verify", out + "/manifest.json"]) == 1


def test_push_resumes_after_interruption(tmp_path, snaps, keyfile, monkeypatch):
    out = build(snaps, str(tmp_path / "out"))
    net = Net(monkeypatch, fail_on_post=3)
    with pytest.raises(KeyboardInterrupt):
        main(["archive", "push", out, "--key", keyfile])
    assert len(json.load(open(out + "/push-state.json"))["items"]) == 2
    net.fail_on_post = None
    assert main(["archive", "push", out, "--key", keyfile]) == 0
    assert net.posts == 5  # the interrupted 3rd post, then 1 item + manifest
    state = json.load(open(out + "/push-state.json"))
    assert len(state["items"]) == 3 and state["manifest_id"]
    assert main(["archive", "push", out, "--key", keyfile]) == 0
    assert net.posts == 5  # nothing re-sent


def test_dry_run_sends_nothing(tmp_path, snaps, keyfile, monkeypatch):
    out = build(snaps, str(tmp_path / "out"))
    net = Net(monkeypatch)
    assert main(["archive", "push", out, "--key", keyfile, "--dry-run"]) == 0
    assert net.posts == 0 and not os.path.exists(out + "/push-state.json")


def test_oversized_item_refused(tmp_path, snaps, keyfile, monkeypatch, capsys):
    out = build(snaps, str(tmp_path / "out"))
    net = Net(monkeypatch)
    monkeypatch.setattr(archive, "free_limit", lambda: 2000)
    assert main(["archive", "push", out, "--key", keyfile]) == 1
    assert net.posts == 0 and "over the free upload limit" in capsys.readouterr().err


def test_bomb_and_garbage_rejected():
    with pytest.raises(archive.ArchiveError):
        archive.load_snapshot_bytes(b"not gzip")
    bomb = gzip.compress(b"0" * (archive.MAX_SNAPSHOT_RAW + 10))
    with pytest.raises(archive.ArchiveError):
        archive.load_snapshot_bytes(bomb)
    with pytest.raises(archive.ArchiveError):
        archive.load_snapshot_bytes(gzip.compress(b'{"hotkeys": []}'))


def test_missing_cryptography_message(monkeypatch, tmp_path):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("cryptography"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    assert main(["archive", "keygen", str(tmp_path / "k")]) == 1


def test_block_hash_recorded_and_checked(tmp_path, snaps, keyfile, monkeypatch, capsys):
    class FakeClient:
        def __init__(self, network):
            pass

        def call(self, method, params):
            assert method == "chain_getBlockHash"
            return ["0x%064x" % b for b in params[0]]

    monkeypatch.setattr(archive, "Client", FakeClient)
    out = str(tmp_path / "out")
    assert main(["archive", "build", snaps, "-o", out]) == 0
    assert json.load(open(out + "/manifest.json"))["entries"][0]["block_hash"] == "0x%064x" % 1000
    net = Net(monkeypatch)
    assert main(["archive", "push", out, "--key", keyfile]) == 0
    p = out + "/manifest.published.json"
    assert main(["archive", "verify", p, "--check-chain"]) == 0
    m = json.load(open(p))
    m["entries"][1]["block_hash"] = "0x" + "0" * 64
    json.dump(m, open(p, "w"))
    assert main(["archive", "verify", p, "--check-chain"]) == 1
    assert "block hash differs" in capsys.readouterr().out


def test_build_accepts_mainnet_endpoint_names_but_not_two_chains(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    for i, net in enumerate(["finney", "lite", "archive"]):
        m = synthetic(seed=i, scenarios=["healthy"])
        m.netuid, m.block, m.network = i + 1, 1000 + i, net
        save_snapshot(m, str(d / ("x%d.json.gz" % i)))
    out = build(str(d), str(tmp_path / "o"))
    assert json.load(open(out + "/manifest.json"))["network"] == "finney"
    m.network = "test"
    save_snapshot(m, str(d / "x2.json.gz"))
    assert main(["archive", "build", str(d), "-o", str(tmp_path / "p"), "--offline"]) == 1


def test_missing_manifest_is_a_clear_error(monkeypatch, capsys):
    import urllib.error

    def gone(url, cap):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(archive, "http_get", gone)
    assert main(["archive", "verify", "A" * 43]) == 1
    assert "cannot download" in capsys.readouterr().err


def test_download_retries_a_dropped_connection(monkeypatch):
    calls = []

    def flaky(url, cap):
        calls.append(url)
        if len(calls) == 1:
            raise ConnectionResetError("reset")
        return b"ok"

    monkeypatch.setattr(archive, "http_get", flaky)
    monkeypatch.setattr(archive.time, "sleep", lambda s: None)
    assert archive.fetch("https://gw/", "B" * 43, 10) == b"ok" and calls[0] == "https://gw/raw/" + "B" * 43


def test_recheck_params_replaces_manifest_and_verifies(tmp_path, snaps, keyfile, monkeypatch, capsys):
    """A version 1 snapshot cannot say whether commit-reveal was off or never set; the manifest carries the answer."""
    import gzip as gz

    p = sorted(os.listdir(snaps))[0]
    path = os.path.join(snaps, p)
    d = json.loads(gz.open(path).read())
    d["version"], d["source"] = 1, "chain"
    d["params"].update(commit_reveal=False, weights_rate_limit=0)
    with gz.open(path, "wb") as fh:
        fh.write(json.dumps(d).encode())
    m = archive.load_snapshot_bytes(open(path, "rb").read())
    assert m.params.commit_reveal is None and m.params.weights_rate_limit == 100

    class FakeClient:
        def __init__(self, network):
            pass

        def call(self, method, params):
            return ["0x%064x" % b for b in params[0]]

    truth = {"commit_reveal": False, "weights_rate_limit": 100, "max_weights_limit": 65535}
    monkeypatch.setattr(archive, "Client", FakeClient)
    calls = []

    def params_at(c, n, h):
        calls.append(n)
        if len(calls) == 1:
            raise archive.RpcError("Historical work rate limit exceeded")   # must wait and try again
        return dict(truth)

    monkeypatch.setattr(archive, "params_at", params_at)
    monkeypatch.setattr(archive.time, "sleep", lambda s: None)
    net = Net(monkeypatch)
    out = str(tmp_path / "out")
    assert main(["archive", "build", snaps, "-o", out]) == 0
    assert "SL501" not in [c for c, _ in json.load(open(out + "/manifest.json"))["entries"][0]["findings"]]
    assert main(["archive", "push", out, "--key", keyfile]) == 0
    first = json.load(open(out + "/push-state.json"))["manifest_id"]
    n = net.posts
    assert main(["archive", "push", out, "--key", keyfile]) == 0 and net.posts == n      # nothing new to send
    assert main(["archive", "build", snaps, "-o", out, "--recheck-params"]) == 0
    e = json.load(open(out + "/manifest.json"))["entries"][0]
    assert e["chain_params"] == truth and "SL501" in [c for c, _ in e["findings"]]
    assert main(["archive", "push", out, "--key", keyfile]) == 0 and net.posts == n + 1  # only the manifest
    second = json.load(open(out + "/push-state.json"))["manifest_id"]
    assert json.loads(net.store[second])["supersedes"] == first and net.tags[second]["Supersedes"] == first
    assert main(["archive", "push", out, "--key", keyfile]) == 0 and net.posts == n + 1
    assert main(["archive", "verify", second, "--check-params"]) == 0
    truth["commit_reveal"] = True
    assert main(["archive", "verify", second, "--check-params"]) == 1
    assert "parameters differ" in capsys.readouterr().out


def test_chain_params_in_manifest_are_type_checked(snaps):
    m = archive.load_snapshot_bytes(open(os.path.join(snaps, "x0.json.gz"), "rb").read())
    for bad in ({"tempo": 1}, {"commit_reveal": 1}, {"weights_rate_limit": "9"}, []):
        with pytest.raises(archive.ArchiveError):
            archive.apply_params(m, bad)
