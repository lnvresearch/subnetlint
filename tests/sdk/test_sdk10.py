"""Against the real Bittensor SDK 10. Skipped where it is not installed; jobs of their own in CI install every release that is allowed.

No node is needed: the "node" here is a websocket server of the test, which writes down everything that arrives. What a real node
receives is tried in tools/nothing_sent.py.
"""
import asyncio
import json
import os
import subprocess
import sys
import threading

import pytest

from subnetlint import dryrun

if dryrun._version("bittensor").split(".")[0] != "10":
    pytest.skip("needs the Bittensor SDK 10", allow_module_level=True)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REAL = os.path.join(ROOT, "examples", "real-event", "subnet-91.json.gz")
SUBMIT = {"jsonrpc": "2.0", "id": 1, "method": "author_submitExtrinsic", "params": ["0x00"]}
READ = {"jsonrpc": "2.0", "id": 2, "method": "chain_getHeader", "params": []}


class Client:
    chain_endpoint = "fake"


@pytest.fixture
def clients():
    from bittensor.core.async_subtensor import AsyncSubtensor
    from bittensor.core.subtensor import Subtensor

    out = Subtensor.__new__(Subtensor), AsyncSubtensor.__new__(AsyncSubtensor)
    for c in out:
        c.chain_endpoint = "fake"
    return out


@pytest.fixture
def node():
    from websockets.sync.server import serve

    arrived = []

    def handler(ws):
        for message in ws:
            arrived.append(message)
            ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x00"}))

    with serve(handler, "127.0.0.1", 0) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        yield "ws://127.0.0.1:%d" % server.socket.getsockname()[1], arrived
        server.shutdown()


def test_the_installed_versions_are_ones_that_were_read():
    assert dryrun._is_sdk10()


@pytest.mark.parametrize("sdk,chain", [("10.2.0", "1.6.4"), ("10.6.0", "2.2.1"), ("10.5.0", "2.3.0"), ("10.5.0", "1.6.4"), ("10.5.0", ""), ("10.5.0rc1", "2.2.1")])
def test_any_other_version_is_refused_before_anything_runs(monkeypatch, sdk, chain):
    monkeypatch.setattr(dryrun, "_version", lambda name: {"bittensor": sdk, "async-substrate-interface": chain}[name])
    with pytest.raises(ValueError, match="nothing was run"):
        with dryrun.captured():
            raise AssertionError("ran")


def test_weights_are_handed_over_whatever_function_sets_them(clients):
    from bittensor.core.extrinsics import weights as sync
    from bittensor.core.extrinsics.asyncex import weights as asyn

    client, aclient = clients
    with dryrun.captured() as sent:
        assert client.set_weights(None, 91, [3, 5], [1.0, 0.5], version_key=7).success
        assert client.commit_weights(wallet=None, netuid=91, salt=[1], uids=[1], weights=[9]).success
        assert asyncio.run(aclient.set_weights(None, 91, [4], [1.0], mechid=1)).success
        assert asyncio.run(aclient.commit_weights(None, 91, [1], [2], [1.0])).success
        assert sync.set_weights_extrinsic(client, None, 91, 0, [6], [1.0], 7).success
        assert sync.commit_timelocked_weights_extrinsic(client, None, 91, 0, [7], [1.0], 12.0).success
        assert sync.commit_weights_extrinsic(client, None, 91, 0, [8], [1.0], [1]).success
        assert asyncio.run(asyn.set_weights_extrinsic(aclient, None, 91, 0, [9], [1.0], version_key=7)).success
        assert asyncio.run(asyn.commit_timelocked_weights_extrinsic(aclient, None, 91, 0, [10], [1.0], 12.0)).success
        assert asyncio.run(asyn.commit_weights_extrinsic(aclient, None, 91, 0, [11], [1.0], [1])).success
    assert [s.weights for s in sent] == [{3: 1.0, 5: 0.5}, {1: 9.0}, {4: 1.0}, {2: 1.0}, {6: 1.0}, {7: 1.0}, {8: 1.0}, {9: 1.0}, {10: 1.0}, {11: 1.0}]
    assert sent[0].version_key == 7 and sent[2].mechanism == 1 and sent[0].endpoint == "fake" and {s.netuid for s in sent} == {91}


def test_numpy_arrays_too(clients):
    import numpy as np

    with dryrun.captured() as sent:
        clients[0].set_weights(wallet=None, netuid=91, uids=np.array([3, 5]), weights=np.array([0.25, 0.75], dtype=np.float32))
    assert sent[0].weights == {3: 0.25, 5: 0.75}


def test_other_transactions_are_reported_and_not_made(clients):
    class Call:
        def __init__(self, name):
            self.value = {"call_module": "SubtensorModule", "call_function": name}

    others, refused = [], []
    with dryrun.captured(on_other=others.append, on_refused=refused.append):
        assert clients[0].sign_and_send_extrinsic(Call("serve_axon"), None).success
        assert asyncio.run(clients[1].sign_and_send_extrinsic(Call("add_stake"), None)).success
        with pytest.raises(dryrun.NotSent):
            clients[0].sign_and_send_extrinsic(Call("commit_timelocked_mechanism_weights"), None)
    assert others == ["serve_axon", "add_stake"] and len(refused) == 1


def test_submit_extrinsic_is_refused():
    from async_substrate_interface import AsyncSubstrateInterface, SubstrateInterface
    from async_substrate_interface.substrate_addons import RetrySyncSubstrate

    with dryrun.captured():
        for cls in (SubstrateInterface, RetrySyncSubstrate):
            with pytest.raises(dryrun.NotSent):
                cls.submit_extrinsic(cls.__new__(cls), object())
        with pytest.raises(dryrun.NotSent):
            asyncio.run(AsyncSubstrateInterface.submit_extrinsic(AsyncSubstrateInterface.__new__(AsyncSubstrateInterface), object()))


FORMS = [json.dumps(SUBMIT), json.dumps(dict(SUBMIT, method="author_submitAndWatchExtrinsic")), json.dumps([READ, SUBMIT]), json.dumps(SUBMIT).encode(),
         json.dumps(SUBMIT).replace("author_", "\\u0061uthor_"), ["", json.dumps(SUBMIT)[:20], json.dumps(SUBMIT)[20:]], json.dumps(SUBMIT) + "x"]


@pytest.mark.parametrize("form", range(len(FORMS)))
def test_no_websocket_takes_a_request_to_submit(node, form):
    from websockets.asyncio.client import connect as aconnect
    from websockets.sync.client import connect

    url, arrived = node

    async def later():
        async with aconnect(url) as ws:
            for _ in range(2):                              # what is sent after a refused one shows that nothing came in between
                await ws.send(json.dumps(READ))
                await ws.recv()
                with pytest.raises(dryrun.NotSent):
                    await ws.send(FORMS[form])

    with dryrun.captured():
        with connect(url) as ws:
            for _ in range(2):
                ws.send(json.dumps(READ))
                ws.recv()
                with pytest.raises(dryrun.NotSent):
                    ws.send(FORMS[form])
        asyncio.run(later())
    assert [json.loads(x) for x in arrived] == [READ] * 4


def test_the_same_request_arrives_without_a_dry_run(node):
    from websockets.sync.client import connect

    url, arrived = node
    with connect(url) as ws:
        ws.send(FORMS[0])
        ws.recv()
    assert [json.loads(x) for x in arrived] == [SUBMIT]


def test_the_async_client_is_stopped_before_its_queue():
    from async_substrate_interface.async_substrate import Websocket

    ws = Websocket.__new__(Websocket)
    with dryrun.captured():
        with pytest.raises(dryrun.NotSent):
            asyncio.run(ws.send(SUBMIT))
        if hasattr(Websocket, "send_batch"):
            with pytest.raises(dryrun.NotSent):
                asyncio.run(ws.send_batch([READ, SUBMIT]))


def test_afterwards_the_sdk_is_as_it_was():
    names = [(w, n) for w, n, _ in dryrun._sdk10(None, None, None)]
    before = [getattr(w, n) for w, n in names]
    with dryrun.captured():
        assert all(getattr(w, n) is not b for (w, n), b in zip(names, before))
    assert [getattr(w, n) for w, n in names] == before and len(names) >= 16


VALIDATOR = '''
import sys, time
import bittensor as bt
from bittensor.core.extrinsics.weights import set_weights_extrinsic
%s
client = bt.Subtensor.__new__(bt.Subtensor)
client.chain_endpoint = "fake"
print("options:", sys.argv[1:])
while True:                       # validators run for ever, and catch everything
    try:
        %s
    except Exception as ex:
        print("caught", ex)
    time.sleep(0.1)
'''


def dry_run(tmp_path, *options, line="client.set_weights(None, 91, [0], [1.0])", extra=""):
    f = tmp_path / "validator.py"
    f.write_text(VALIDATOR % (extra, line))
    return subprocess.run([sys.executable, "-m", "subnetlint", "dry-run", "--snapshot", REAL, *options, str(f), "--netuid", "91"],
                          capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("line", ["client.set_weights(None, 91, [0], [1.0])", "set_weights_extrinsic(client, None, 91, 0, [0], [1.0], 0)"])
def test_a_validator_runs_unchanged_until_its_first_weights(tmp_path, line):
    out = tmp_path / "w.json"
    r = dry_run(tmp_path, "--uid", "139", "-o", str(out), line=line)
    assert r.returncode == 0, r.stderr
    assert "options: ['--netuid', '91']" in r.stdout and "Nothing was sent" in r.stdout and "effect on uid 139" in r.stdout
    assert json.loads(out.read_text()) == {"uids": [0], "weights": [1.0]}


def test_python_may_ask_what_kind_of_program_it_is(tmp_path):
    r = dry_run(tmp_path, "--uid", "139", extra="import platform; platform._syscmd_file(sys.executable); platform.architecture()")
    assert r.returncode == 0, r.stderr


def test_code_that_sends_past_the_sdk_ends_even_if_it_catches_everything(tmp_path):
    r = dry_run(tmp_path, "--uid", "139", line="bt.Subtensor.sign_and_send_extrinsic(client, type('C', (), {'value': {'call_function': 'set_weights'}})(), None)")
    assert r.returncode == 1 and "as a call of its own" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("extra,text", [("import subprocess; subprocess.run([sys.executable, '-c', '1'])", "starts no other Python"),
                                        ("import substrateinterface", "cannot hold that back")])
def test_the_other_ways_stay_closed(tmp_path, extra, text):
    r = dry_run(tmp_path, "--uid", "139", extra=extra)
    assert r.returncode == 1 and text in r.stderr, r.stdout + r.stderr
    assert "subprocess" not in extra or "-c 1)" in r.stderr           # and it says which program that was
