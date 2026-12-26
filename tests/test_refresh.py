"""tools/refresh.py builds a site only from a complete and plausible answer. A small node on this computer plays the good and the bad days."""
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from subnetlint import chain as C
from subnetlint.sim.gen import synthetic

from fake_chain import build_storage, compact, vec

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
TOOL = os.path.join(ROOT, "tools", "refresh.py")
if not os.path.exists(TOOL):
    pytest.skip("the tool is in the repository, not in the source package", allow_module_level=True)
if not shutil.which("node") and not os.environ.get("CI"):
    pytest.skip("needs node", allow_module_level=True)
spec = importlib.util.spec_from_file_location("refresh", TOOL)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)

BLOCK, NOW = 9_800_000, 1_800_000_000
IDS = list(range(1, 9))
LISTED = "0x" + C.prefix("NetworksAdded").hex()


def split(*parts):
    return vec([x * 2 ** 64 for x in parts], "<Q")


def storage(ids):
    st = {}
    for n in ids:
        m = synthetic(24, 4, seed=n)
        m.netuid, m.block = n, BLOCK
        m.last_update[:], m.params.tempo = BLOCK - 50, 300        # not the default, so that a hole makes a difference
        m.registered_at[:] = BLOCK - 90_000
        pubs = [bytes([n, i]) * 16 for i in range(m.n)]
        st.update(build_storage(m, pubs))
        name = b"Subnet %d" % n
        for item, raw in {"LastEpochBlock": struct.pack("<Q", BLOCK - 100), "SubnetAlphaOutEmission": struct.pack("<Q", 10 ** 9), "Kappa": b"\0\x99",
                          "SubnetOwner": b"\xee" * 32, "SubnetOwnerHotkey": pubs[-1], "PendingEpochAt": bytes(8), "SubnetEmissionWeights": split(0, 0, 0.18, 0.5, 0.32),
                          "SubnetIdentitiesV3": compact(len(name)) + name, "Yuma3On": bytes([n % 2]), "BondsPenalty": b"\xff\xff"}.items():
            st[C.netuid_key(item, n)] = raw
        for i in range(4):                                    # bonds and parents of the validators: none, but set
            st[C.prefix("Bonds") + C.u16(n) + C.u16(i)] = b"\0"
            st[C.prefix("ParentKeys") + C.blake2_128_concat(pubs[i]) + C.u16(n)] = b"\0"
        for i in range(m.n):
            st.setdefault(C.prefix("Axons") + C.u16(n) + C.blake2_128_concat(pubs[i]), bytes(34))
        st[C.prefix("NetworksAdded") + C.u16(n)] = b"\1"
    st[C.prefix("NetworksAdded") + C.u16(0)] = b"\1"
    st[C.prefix("StakeThreshold")], st[C.prefix("OwnedHotkeys") + C.blake2_128_concat(b"\xee" * 32)] = bytes(8), b"\0"
    st[C.prefix("TotalNetworks")] = struct.pack("<H", len(ids) + 1)
    st[C.twox128("Timestamp") + C.twox128("Now")] = struct.pack("<Q", NOW * 1000)
    return st


class Node:
    """A JSON-RPC node. ``fault(method, params, answer)`` may change an answer or raise an HTTP status."""

    def __init__(self, st):
        self.st, self.fault, self.asked, self.busy, self.most = st, None, [], 0, 0
        node = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                node.busy += 1
                node.most = max(node.most, node.busy)
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                node.asked.append(q["method"])
                status, out = 200, {"jsonrpc": "2.0", "id": q["id"], "result": node.answer(q["method"], q["params"])}
                if node.fault:
                    try:
                        out = node.fault(q["method"], q["params"], out)
                    except IOError as ex:
                        status, out = ex.args[0], {}
                body = out if isinstance(out, bytes) else json.dumps(out).encode()
                node.busy -= 1
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method, params):
        if method in ("chain_getFinalizedHead", "chain_getBlockHash"):
            return "0xabc"
        if method == "chain_getHeader":
            return {"number": hex(BLOCK)}
        if method == "state_getKeysPaged":
            return sorted("0x" + k.hex() for k in self.st if ("0x" + k.hex()).startswith(params[0]))
        get = lambda k: "0x" + self.st[bytes.fromhex(k[2:])].hex() if bytes.fromhex(k[2:]) in self.st else None  # noqa: E731
        return get(params[0]) if method == "state_getStorage" else [{"block": "0xabc", "changes": [[k, get(k)] for k in params[0]]}]


@pytest.fixture
def node(monkeypatch):
    monkeypatch.setattr(refresh, "BYTES", (1000, 3_000_000))
    monkeypatch.setattr(refresh, "SAMPLE", 1)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    n = Node(storage(IDS))
    yield n
    n.server.shutdown()
    n.server.server_close()


def published(ids=IDS, **more):
    return dict({"block": BLOCK - 7200, "time": NOW - 86400, "subnets": [[n, "Subnet %d" % n, 50, 24, 4] for n in ids]}, **more)


def run(node, tmp_path, before=None, second=None, clock=NOW + 40, **polite):
    return refresh.refresh(str(tmp_path / "site"), before or published(), node.url, second or node.url, lambda: clock, **dict({"pause": 0}, **polite))


def refused(node, tmp_path, why, **more):
    with pytest.raises((refresh.Stop, C.RpcError), match=why):
        run(node, tmp_path, **more)
    assert not (tmp_path / "site").exists() and not list(tmp_path.iterdir())


def test_a_good_day(node, tmp_path):
    index = run(node, tmp_path)
    site = tmp_path / "site"
    assert [s[0] for s in index["subnets"]] == IDS and index["block"] == BLOCK and index["time"] == NOW
    assert refresh.webdemo.read(str(site / "try" / "data" / "index.js")) == index and index["when"] == "15 January 2027, 08:00 UTC"
    assert sorted(os.listdir(str(site / "try" / "data"))) == sorted(["index.js"] + ["%d.js" % n for n in IDS])
    for name in ("index.html", "try/page.js", "try/fixed/60.js", "try/fixed/index.js"):
        assert (site / name).read_bytes() == open(os.path.join(ROOT, "docs", name), "rb").read()
    assert node.most == 1 and len(node.asked) < 12 * (len(IDS) + 2)


def test_the_forecasts_of_the_day(node, tmp_path):
    (tmp_path / "book").mkdir()
    run(node, tmp_path, forecasts=str(tmp_path / "book"))
    with open(str(tmp_path / "book" / ("%d.json" % BLOCK)), encoding="ascii") as fh:
        d = json.load(fh)
    assert (d["block"], d["time"], d["payouts"]) == (BLOCK, NOW, [1, 2, 20]) and sorted(map(int, d["subnets"])) == IDS
    assert d["subnets"]["1"]["set"]["yuma3"] is True and d["subnets"]["1"]["if"]["yuma3"]["to"] is False


def test_no_forecasts_from_a_bad_day(node, tmp_path):
    (tmp_path / "book").mkdir()
    with pytest.raises(refresh.Stop):
        run(node, tmp_path, before=published(range(1, 40)), forecasts=str(tmp_path / "book"))
    assert not os.listdir(str(tmp_path / "book"))


def test_the_node_is_down(node, tmp_path):
    node.server.shutdown()
    node.server.server_close()
    refused(node, tmp_path, "cannot reach")


def test_a_node_in_trouble_is_left_alone(node, tmp_path):
    def busy(method, params, out):
        raise IOError(503)
    node.fault = busy
    refused(node, tmp_path, "failed after 4 attempts")
    assert len(node.asked) == 4

    def every_other(method, params, out):
        if len(node.asked) % 2:
            raise IOError(429)
        return out
    node.asked, node.fault = [], every_other
    refused(node, tmp_path, "too many failed requests", waits=5)
    assert len(node.asked) < 15


def test_one_request_that_took_the_node_too_long(node, tmp_path):
    """Seen on a public node on 24 December 2026: status 200, and an error inside. The next try is answered."""
    def slow(method, params, out):
        return out if len(node.asked) != 20 else {"id": 1, "error": {"code": -32603, "message": "Internal error", "data": "Request timeout"}}
    node.fault = slow
    assert len(run(node, tmp_path)["subnets"]) == len(IDS)


def test_out_of_time(node, tmp_path):
    refused(node, tmp_path, "out of time", minutes=0)


def test_an_answer_that_drips():
    """A limit per read does not end it, so the limit for the whole run has to."""
    c = refresh.Polite("http://127.0.0.1:9", minutes=0.005)

    class Drip:
        def read1(self, size):
            threading.Event().wait(0.01)
            return b"x"
    with pytest.raises(OSError, match="out of time"):
        c._read(Drip())
    with pytest.raises(refresh.Stop, match="out of time"):
        c._waiting("anything")


def test_the_node_drops_the_block_half_way(node, tmp_path):
    def pruned(method, params, out):
        return out if len(node.asked) < 30 else {"id": 1, "error": {"code": 4003, "message": "Client error: UnknownBlock: State already discarded"}}
    node.fault = pruned
    refused(node, tmp_path, "discarded")
    assert len(node.asked) == 30                              # one error is enough, and nobody else is asked


@pytest.mark.parametrize("body", [b"", b"<html>busy</html>", b'{"jsonrpc": "2.0", "id": 1, "resu', b"[]", b"null"])
def test_no_json_or_half_of_it(node, tmp_path, body):
    node.fault = lambda method, params, out: body if len(node.asked) > 20 else out
    refused(node, tmp_path, "failed after 4 attempts")


def test_half_of_the_values(node, tmp_path):
    def half(method, params, out):
        if method == "state_queryStorageAt":
            out["result"][0]["changes"] = out["result"][0]["changes"][::2]
        return out
    node.fault = half
    refused(node, tmp_path, "left out")


@pytest.fixture
def other():
    n = Node(storage(IDS))
    yield n
    n.server.shutdown()
    n.server.server_close()


def without(item, netuid=None):
    """A fault: these values come as "not set", for one subnet or for all."""
    start = "0x" + (C.prefix(item) if netuid is None else C.netuid_key(item, netuid)).hex()

    def empty(method, params, out):
        if method == "state_queryStorageAt":
            out["result"][0]["changes"] = [[k, None if k.startswith(start) else v] for k, v in out["result"][0]["changes"]]
        return out
    return empty


@pytest.mark.parametrize("item", ["Keys", "Weights", "TotalHotkeyAlpha", "SubnetworkN", "LastEpochBlock", "SubnetAlphaOutEmission", "SubnetIdentitiesV3",
                                  "Kappa", "Yuma3On", "SubnetOwnerHotkey", "Axons"])
def test_values_that_are_there_come_as_not_set(node, other, tmp_path, item):
    node.fault = without(item)
    refused(node, tmp_path, "not set on|says something else|other values|look odd|voting validators|lost all their votes", second=other.url)


@pytest.mark.parametrize("item", ["Incentive", "Dividends", "ValidatorPermit", "LastUpdate", "Weights", "SubnetEmissionWeights", "SubnetIdentitiesV3", "Kappa", "Tempo"])
def test_one_subnet_with_a_hole_is_read_again(node, other, tmp_path, item):
    """Not in the day's sample, so it is the hole itself that makes the program ask."""
    assert refresh.sample({n: {"null": False, "several": False} for n in IDS}, BLOCK) != [5]
    node.fault = without(item, 5)
    refused(node, tmp_path, "subnet 5: another node gives other values", second=other.url)


def test_numbers_and_names_cut_short(node, tmp_path):
    for item in ("Tempo", "Kappa", "SubnetIdentitiesV3", "SubnetAlphaOutEmission"):
        key = C.netuid_key(item, 5)
        whole, node.st[key] = node.st[key], node.st[key][:-1]
        refused(node, tmp_path, "cannot be read")
        node.st[key] = whole


@pytest.mark.parametrize("item, raw, why", [
    ("SubnetEmissionWeights", split(0, 0, 0.1, 0.05, 0.05), "unusual split"), ("LastEpochBlock", None, "LastEpochBlock not set"),
    ("LastEpochBlock", struct.pack("<Q", 9_000_000), "no epoch for weeks"), ("Incentive", vec([30000] + [0] * 23, "<H"), "add up to 0.458")])
def test_an_odd_subnet_is_published_if_both_nodes_say_so(node, tmp_path, capsys, item, raw, why):
    key = C.netuid_key(item, 5)
    node.st[key] = raw
    if raw is None:
        del node.st[key]
    index = run(node, tmp_path)
    assert [s[0] for s in index["subnets"]] == IDS and "out" not in index
    assert why in capsys.readouterr().out.split("subnet 5: another node says the same, which was asked because of: ")[1].splitlines()[0]


@pytest.mark.parametrize("item, raw, why", [("SubnetworkN", None, "it has no uids yet"), ("SubnetEpochConsensus", b"\x09", "it follows rules this page does not know yet")])
def test_a_subnet_that_cannot_be_calculated_is_named(node, other, tmp_path, item, raw, why):
    key = C.netuid_key(item, 5)
    node.st[key] = raw
    if raw is None:
        del node.st[key]
    refused(node, tmp_path, "subnet 5: another node says something else", second=other.url)
    index = run(node, tmp_path)
    assert index["out"] == [[5, why]] and [s[0] for s in index["subnets"]] == [n for n in IDS if n != 5]
    assert not (tmp_path / "site" / "try" / "data" / "5.js").exists()


def test_too_many_that_cannot_be_calculated(node, tmp_path):
    for n in (2, 3, 4, 5):
        node.st[C.netuid_key("SubnetEpochConsensus", n)] = b"\x09"
    refused(node, tmp_path, "too many subnets look odd")


def test_the_second_node_sees_other_data(node, other, tmp_path):
    for n in IDS:                                             # there, the validator with the most stake has voted for one miner only
        other.st[C.prefix("Weights") + C.u16(n) + C.u16(0)] = b"\4" + struct.pack("<HH", 9, 65535)
    refused(node, tmp_path, "another node gives other values", second=other.url)


def test_the_command_line_says_something_else(node, tmp_path, monkeypatch):
    real = refresh.page
    monkeypatch.setattr(refresh, "page", lambda *a: dict(real(*a), dividends=[0.5] * 24))
    refused(node, tmp_path, "on the command line and 0.500000 on the page")


def test_the_second_node_gets_one_request_at_a_time_too(node, other, tmp_path):
    run(node, tmp_path, second=other.url)
    assert other.most == 1 and 0 < len(other.asked) < 12
    shutil.rmtree(str(tmp_path / "site"))
    other.fault, other.asked = lambda method, params, out: (_ for _ in ()).throw(IOError(503)), []
    refused(node, tmp_path, "failed after 4 attempts", second=other.url)
    assert len(other.asked) == 4


def test_half_of_the_list(node, tmp_path):
    def short(method, params, out):
        if method == "state_getKeysPaged":
            out["result"] = out["result"][::2]
        return out
    node.fault = short
    refused(node, tmp_path, "the chain counts 9")


def test_a_subnet_that_is_really_gone(node, tmp_path):
    index = run(node, tmp_path, before=published(IDS + [77]))
    assert [s[0] for s in index["subnets"]] == IDS and not (tmp_path / "site" / "try" / "data" / "77.js").exists()


def test_a_subnet_that_only_looks_gone(node, tmp_path):
    def hidden(method, params, out):
        if method == "state_getKeysPaged":
            out["result"].remove(LISTED + C.u16(5).hex())
        if params and params[0] == "0x" + C.prefix("TotalNetworks").hex():        # and the count is wrong as well
            out["result"] = "0x0800"
        return out
    node.fault = hidden
    refused(node, tmp_path, "subnet 5 is missing")


def test_too_many_gone_or_new(node, tmp_path):
    refused(node, tmp_path, "6 subnets gone", before=published(IDS + list(range(50, 56))))
    refresh_new = published([1])
    refresh.NEW, was = 5, refresh.NEW
    try:
        refused(node, tmp_path, "7 new", before=refresh_new)
    finally:
        refresh.NEW = was


def test_a_long_standstill_does_not_last_for_ever(node, tmp_path):
    """The limits are per day: five weeks without a refresh, and six subnets gone since."""
    index = run(node, tmp_path, before=published(IDS + list(range(50, 56)), block=BLOCK - 35 * 7200))
    assert [s[0] for s in index["subnets"]] == IDS


def test_two_runs_into_one_directory(node, tmp_path, monkeypatch):
    real = refresh.check_results

    def meanwhile(*args):
        (tmp_path / "site").mkdir()
        (tmp_path / "site" / "here first").write_text("")
        return real(*args)
    monkeypatch.setattr(refresh, "check_results", meanwhile)
    with pytest.raises(OSError):
        run(node, tmp_path)
    assert os.listdir(str(tmp_path / "site")) == ["here first"]


@pytest.mark.parametrize("text", ["", "<html>", "null", "[1]", '{"block": "9", "subnets": []}', '{"block": 9, "subnets": null}', '{"subnets": []}'])
def test_a_published_list_that_makes_no_sense(node, tmp_path, capsys, text):
    f = tmp_path / "index.js"
    f.write_text("subnetlintIndex(%s);\n" % text)
    assert refresh.main([str(tmp_path / "site"), "--previous", str(f), "--network", node.url]) == 1
    assert "What is published stays." in capsys.readouterr().err and not (tmp_path / "site").exists()


def test_the_list_of_packages_is_one_that_pip_reads():
    with open(os.path.join(ROOT, "tools", "refresh-requirements.txt"), encoding="ascii") as fh:
        lines = fh.read().splitlines()
    assert all(re.fullmatch(r"#.*|[a-z0-9-]+==[0-9.]+ \\|    --hash=sha256:[0-9a-f]{64}( \\)?|    # .*", x) for x in lines)
    assert {"numpy", "pytest"} <= {x.split("==")[0] for x in lines if "==" in x}


@pytest.mark.parametrize("clock, before, why", [
    (NOW + 7200, {}, "clock"), (NOW - 7200, {}, "clock"), (0, {}, "clock"), (NOW, {"block": BLOCK}, "not newer"), (NOW, {"block": BLOCK + 9}, "not newer"),
    (NOW, {"time": NOW + 5}, "not newer")])
def test_a_wrong_clock_or_an_old_block(node, tmp_path, clock, before, why):
    refused(node, tmp_path, why, clock=clock, before=published(**before))
    assert len(node.asked) == 3


def test_sizes_that_cannot_be(node, tmp_path):
    refused(node, tmp_path, "uids in all", before=published(subnets=[[n, "", 50, 240, 4] for n in IDS[:4]] + [[n, "", 50, 24, 4] for n in IDS[4:]]))
    refused(node, tmp_path, "lost more than half", before=published(subnets=[[n, "", 50, 60, 4] for n in IDS]))
    refresh.BYTES = (10 ** 6, 10 ** 7)
    refused(node, tmp_path, "bytes")


def test_what_the_program_says_and_returns(node, tmp_path):
    """From the command line: status 1, one sentence, no site. The published list may be of the format before this tool."""
    old = tmp_path / "index.js"
    old.write_text("subnetlintIndex(%s);\n" % json.dumps({"block": 9785384, "when": "", "found": {}, "subnets": [[n, "", 50] for n in IDS]}))
    done = subprocess.run([sys.executable, TOOL, str(tmp_path / "site"), "--previous", str(old), "--network", node.url], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True, env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src")))
    assert done.returncode == 1 and "clock" in done.stderr and "What is published stays." in done.stderr and "Traceback" not in done.stderr
    assert not (tmp_path / "site").exists() and abs(time.time() - NOW) > 60
