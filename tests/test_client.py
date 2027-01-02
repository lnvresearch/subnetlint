"""The JSON-RPC client against a real HTTP server on localhost."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from subnetlint import chain as C


class Node:
    """Answers with the status codes in ``script``, then with 200. Counts connections."""

    def __init__(self, script=(), headers=None, drop=False):
        self.script, self.headers, self.drop, self.connections, self.requests = list(script), headers or {}, drop, 0, 0
        node = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                node.connections += 1
                super().setup()

            def do_POST(self):
                node.requests += 1
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status = node.script.pop(0) if node.script else 200
                body = json.dumps({"id": req["id"], "result": req["method"]}).encode()
                self.send_response(status)
                for k, v in dict(node.headers, **{"Content-Length": str(len(body))}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
                if node.drop:                       # hang up without announcing it
                    self.close_connection = True

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_port

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def node(monkeypatch):
    made = []
    monkeypatch.setenv("no_proxy", "*")

    def make(*a, **k):
        made.append(Node(*a, **k))
        return made[-1]
    yield make
    for n in made:
        n.close()


@pytest.fixture
def naps(monkeypatch):
    slept = []
    monkeypatch.setattr(C.time, "sleep", slept.append)
    return slept


def test_one_connection_serves_many_calls(node):
    n = node()
    c = C.Client(n.url)
    assert [c.call("a"), c.call("b"), c.call("c")] == ["a", "b", "c"]
    assert n.connections == 1 and c.network == "custom"


def test_a_closed_idle_connection_is_reopened_without_waiting(node, naps):
    n = node(drop=True)
    c = C.Client(n.url)
    assert [c.call("a"), c.call("b"), c.call("c")] == ["a", "b", "c"]
    assert naps == []


def test_a_busy_node_is_asked_again_and_the_user_is_told(node, naps):
    said = []
    c = C.Client(node([429, 503]).url, on_wait=said.append)
    assert c.call("x") == "x"
    assert naps == [2.0, 4.0] and "429" in said[0]


def test_retry_after_is_respected(node, naps):
    assert C.Client(node([429], {"Retry-After": "7"}).url).call("x") == "x"
    assert naps == [7.0]


def test_a_wrong_address_fails_at_once(node):
    t = time.time()
    with pytest.raises(C.RpcError, match="cannot reach 127.0.0.1"):
        C.Client("http://127.0.0.1:9").call("x")
    with pytest.raises(C.RpcError, match="cannot reach .*404"):
        C.Client(node([404, 404]).url).call("x")
    assert time.time() - t < 5


def test_a_hiccup_after_the_node_has_answered_is_waited_out(node, naps, monkeypatch):
    c = C.Client(node().url)
    assert c.call("a") == "a"
    real, left = c._post, [2]

    def offline(body):
        if left[0]:
            left[0] -= 1
            raise C.socket.gaierror(8, "nodename nor servname provided")
        return real(body)

    monkeypatch.setattr(c, "_post", offline)
    assert c.call("b") == "b" and naps == [2.0, 4.0]


def test_a_misspelt_network_is_refused_before_any_request():
    for bad in ("finny", "wss://entrypoint-finney.opentensor.ai", "http://"):
        with pytest.raises(ValueError, match="unknown network"):
            C.Client(bad)


class _Chain:
    """A node that has dropped its old state."""

    def __init__(self, network="finney", **kw):
        self.network, self.timeout, self.retries, self.on_wait = network, 1, 1, None
        self.source = network

    def head(self):
        return "0xtop", 1000

    def call(self, method, params):
        return "%s@%d" % (self.source, params[0])

    hash_of = C.Client.hash_of

    def one(self, key, at):
        if at == "finney@10" or at == "test@10":
            raise C.RpcError("state already discarded")


def test_an_old_block_comes_from_an_archive_node(monkeypatch):
    monkeypatch.setattr(C, "Client", _Chain)
    c, at, block = C.pinned(_Chain(), 10)
    assert (at, block, c.network) == ("archive@10", 10, "finney")
    assert C.pinned(_Chain(), 990)[1] == "finney@990" and C.pinned(_Chain())[1:] == ("0xtop", 1000)
    with pytest.raises(C.RpcError):
        C.pinned(_Chain("test"), 10)
    with pytest.raises(ValueError, match="not finalized"):
        C.pinned(_Chain(), 1001)
    with pytest.raises(ValueError, match="bad block"):
        C.pinned(_Chain(), -5)


def test_a_value_the_node_has_dropped_is_read_from_the_archive(monkeypatch):
    """A public node gave TaoWeight of an old block from a cache and had dropped the rest: ``backtest`` stopped there."""
    asked = []

    def post(self, body):
        method, params = (json.loads(body)[k] for k in ("method", "params"))
        asked.append((self.url, params[0]))
        if self.url != C.ENDPOINTS["archive"] and params[0] != "0x01":
            return b'{"error": {"code": 4003, "message": "Client error: UnknownBlock: State already discarded for 0xold"}}'
        return b'{"result": "0x05"}'

    monkeypatch.setattr(C.Client, "_post", post)
    c, near, far = C.Client("finney"), C.ENDPOINTS["finney"], C.ENDPOINTS["archive"]
    assert [c.one(bytes([k]), "0xold") for k in (1, 2, 3)] == [b"\x05"] * 3
    assert asked == [(near, "0x01"), (near, "0x02"), (far, "0x02"), (far, "0x03")]      # asked in vain once, not for every value
    for other in ("test", "http://127.0.0.1:1"):                                       # no such archive for another chain
        with pytest.raises(C.RpcError, match="discarded"):
            C.Client(other).one(b"\x02", "0xold")


def test_a_node_that_leaves_values_out_is_not_believed():
    c = C.Client("finney")
    c.call = lambda method, params: [{"changes": [["0x01", "0x05"]]}]
    assert c.query([b"\x01"], "0x") == [b"\x05"]
    with pytest.raises(C.RpcError, match="left out 1 of 2"):
        c.query([b"\x01", b"\x02"], "0x")
    c.call = lambda method, params: None
    with pytest.raises(C.RpcError):
        c.query([b"\x01"], "0x")
    for ask in (lambda: c.hash_of(5), lambda: c.number("0x")):
        with pytest.raises(C.RpcError, match="does not know block"):
            ask()


def test_a_node_that_repeats_itself_does_not_hang_the_list():
    c = C.Client("finney")
    page = ["0x" + (b"\x00" * 32 + C.struct.pack("<H", k)).hex() for k in range(500)]
    c.call = lambda method, params: page
    assert c.list_netuids() == list(range(500))


def test_garbage_from_a_node_is_an_error_of_the_node():
    from fake_chain import FakeClient, build_storage
    from subnetlint.sim import synthetic
    m = synthetic(n=20, validators=4)
    st = build_storage(m, [bytes([i + 1]) * 32 for i in range(m.n)])
    st[C.netuid_key("Incentive", m.netuid)] = b"\xfe\xff\xff\xff"
    with pytest.raises(C.RpcError, match="cannot be read"):
        C.fetch_metagraph(m.netuid, client=FakeClient(st, block=m.block))


@pytest.mark.parametrize("answer", ["foo", [1], 5, None, {}])
def test_answers_that_make_no_sense_are_errors_of_the_node(answer):
    c = C.Client("finney")
    c.call = lambda method, params=None: answer
    for read in (c.head, c.list_netuids, lambda: c.number("0x00"), lambda: c.query([b"a"], "0x00")):
        with pytest.raises(C.RpcError):
            read()


def test_a_node_that_lacks_the_block_halfway_is_replaced_by_the_archive(monkeypatch):
    asked = []

    def read(c, netuid, at, block):
        asked.append((c.url, c.network))
        if c.url != C.ENDPOINTS["archive"]:
            raise C.RpcError("state_queryStorageAt: {'code': 4003, 'message': 'UnknownBlock: State already discarded'}")
        return "subnet"

    monkeypatch.setattr(C, "_read", read)
    monkeypatch.setattr(C.Client, "number", lambda self, at: 5)
    assert C.fetch_metagraph(4, client=C.Client("finney"), at="0x01") == "subnet"
    assert asked == [(C.ENDPOINTS["finney"], "finney"), (C.ENDPOINTS["archive"], "finney")]
    with pytest.raises(C.RpcError, match="discarded"):              # another network has no such archive
        C.fetch_metagraph(4, client=C.Client("test"), at="0x01")
