"""Against the real Bittensor SDK. Skipped where it is not installed; a job of its own in CI installs it."""
import asyncio
import itertools
import json
import os
import random
import subprocess
import sys

import pytest

bt = pytest.importorskip("bittensor", minversion="11")

from bittensor import emission_weights as ew  # noqa: E402
from bittensor.executor import Executor  # noqa: E402
from bittensor.hyperparams import to_raw  # noqa: E402
from bittensor.intents.hyperparameters import OWNER_HYPERPARAMETERS  # noqa: E402

from subnetlint import btcli, dryrun  # noqa: E402
from subnetlint.model import load_snapshot  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REAL = os.path.join(ROOT, "examples", "real-event", "subnet-91.json.gz")
M = load_snapshot(REAL)


def ours(name, unit, text):
    try:
        return int(btcli._raw(name, unit, text, M))
    except ValueError as ex:
        return "root only" if "only root" in str(ex) else "refused"


@pytest.mark.parametrize("name", [n for n, v in btcli.NAMES.items() if v[1] != "mode"])
def test_values_are_read_as_btcli_reads_them(name):
    unit, rng = btcli.NAMES[name][1], random.Random(name)
    top = {"u16": 65535, "per_million": 1_000_000, "factor": 60_000}.get(unit, 40_000)
    texts = ["%.*f" % (rng.randint(1, 6), rng.random()) for _ in range(300)] + [str(rng.randint(0, top)) for _ in range(300)]
    for text in texts + ["0", "1", "0.0", "1.0", "true", "False", "65535", "65536", "1000001", "-1", "1e-1", "abc", "nan"]:
        try:
            theirs = int(to_raw(name, text))
        except (ValueError, OverflowError):
            theirs = "refused"
        if theirs != "refused" and unit == "factor":
            theirs = max(1, theirs * M.params.tempo // 1000)
        if theirs != "refused" and name == "bonds_moving_avg" and theirs > btcli.OWNER_MAX_MOVING_AVERAGE:
            theirs = "root only"                                    # btcli sends it, the chain refuses it from an owner
        assert ours(name, unit, text) == theirs, text


def test_owners_can_set_what_we_say_they_can():
    assert set(btcli.NAMES) <= set(OWNER_HYPERPARAMETERS)
    assert not set(btcli.ROOT_ONLY) & set(OWNER_HYPERPARAMETERS)


def test_emission_parts_are_rescaled_as_btcli_does_it():
    rng = random.Random(2)
    for _ in range(300):
        x = [rng.choice([0, rng.random()]) for _ in range(4)] + [rng.random()]
        parts = [int(v / sum(x) * ew.ONE) for v in x]
        parts[parts.index(max(parts))] += ew.ONE - sum(parts)
        k, share = rng.randrange(5), "%.1f%%" % (100 * rng.random())
        want = ew.renormalize(parts, {k: ew.parse_share(share)}, 0)
        assert btcli.rescale([p / ew.ONE for p in parts], k, btcli._share(share)) == pytest.approx([p / ew.ONE for p in want], abs=1e-12)


def test_btcli_takes_the_emission_command_we_print():
    rng = random.Random(3)
    for _ in range(200):
        x = [rng.random() for _ in range(5)]
        words = btcli.command_for(M, "emission_split", [v / sum(x) for v in x]).split()
        given = dict(zip(words[6::2], words[7::2]))
        assert sum(ew.absorb_rounding([ew.parse_share(given.get("--" + s, "0")) for s in btcli.SLOTS], 0)) == ew.ONE


class Node:
    """Stands in for a node. Any attempt to use it for sending is written down."""
    endpoint, used = "fake", ()

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            self.used += (name,)
        return call


def test_every_way_of_sending_is_held_back():
    from bittensor._transport.rpc import RpcSession

    node, ex, others = Node(), None, []
    ex = Executor(node)
    weights = bt.SetWeights(netuid=91, uids=[3, 5], weights=[1.0, 0.5], version_key=7)
    before = Executor.execute, RpcSession._submit
    with dryrun.captured(on_other=others.append) as sent:
        assert asyncio.run(ex.execute(weights, object())).success
        assert asyncio.run(ex.execute_tool("set_weights", {"netuid": 91, "weights": {"4": 1.0}}, object())).success
        assert asyncio.run(ex.submit_shielded(bt.CommitWeights(netuid=91, uids=[1], weights=[1.0]), object())).success
        assert asyncio.run(ex.execute(bt.SetHyperparameter(netuid=91, name="yuma3_enabled", value=True), object())).success
        with pytest.raises(dryrun.NotSent):
            asyncio.run(ex.submit_call(object(), object()))
        session = RpcSession.__new__(RpcSession)
        session._ids = itertools.count(1)
        for method in ("author_submitExtrinsic", "author_submitAndWatchExtrinsic"):
            with pytest.raises(dryrun.NotSent):
                asyncio.run(session.request(method, ["0x00"]))
            with pytest.raises(dryrun.NotSent):
                asyncio.run(session.request_batch([("chain_getHeader", []), (method, ["0x00"])]))
    assert [s.weights for s in sent] == [{3: 1.0, 5: 0.5}, {4: 1.0}, {1: 1.0}] and sent[0].version_key == 7
    assert others == ["set_hyperparameter"] and node.used == ()
    assert (Executor.execute, RpcSession._submit) == before                 # and afterwards the SDK is as it was


VALIDATOR = '''
import asyncio, subprocess, sys
import bittensor as bt
from bittensor.executor import Executor

class Node:
    endpoint = "fake"

print("options:", sys.argv[1:])
%s
while True:                       # validators run for ever
    asyncio.run(Executor(Node()).execute(bt.SetWeights(netuid=91, uids=[%s], weights=[%s]), None))
'''


def dry_run(tmp_path, *options, uids="0", weights="1.0", extra=""):
    f = tmp_path / "validator.py"
    f.write_text(VALIDATOR % (extra, uids, weights))
    return subprocess.run([sys.executable, "-m", "subnetlint", "dry-run", "--snapshot", REAL, *options, str(f), "--netuid", "91"],
                          capture_output=True, text=True, timeout=120)


def test_a_validator_runs_unchanged_until_its_first_weights(tmp_path):
    out = tmp_path / "w.json"
    r = dry_run(tmp_path, "--uid", "139", "-o", str(out))
    assert r.returncode == 0, r.stderr
    assert "options: ['--netuid', '91']" in r.stdout and "Nothing was sent" in r.stdout and "effect on uid 139" in r.stdout
    assert json.loads(out.read_text()) == {"uids": [0], "weights": [1.0]}


def test_the_wallet_or_uid_has_to_be_known_and_trust_can_be_a_gate(tmp_path):
    r = dry_run(tmp_path)
    assert r.returncode == 1 and "give --uid" in r.stderr
    r = dry_run(tmp_path, "--uid", "139", "--min-vtrust", "0.9", uids="7, 8, 9", weights="1, 1, 1")
    assert r.returncode == 2 and "is below 0.900" in r.stderr


@pytest.mark.parametrize("extra", ["subprocess.run([sys.executable, '-c', '1'])", "import os; os.system('python3 -c 1')",
                                   "subprocess.run('cd . && /usr/bin/python3 -c 1', shell=True)", "import os; os.execvp('btcli', ['btcli'])",
                                   "import multiprocessing as mp\nmp.get_context('spawn').Process(target=print).start()"])
def test_no_other_python_can_start_and_send(tmp_path, extra):
    r = dry_run(tmp_path, "--uid", "139", extra=extra)
    assert r.returncode == 1 and "starts no other Python" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("extra", ["import substrateinterface", "from async_substrate_interface import AsyncSubstrateInterface"])
def test_no_other_library_can_send(tmp_path, extra):
    r = dry_run(tmp_path, "--uid", "139", extra=extra)
    assert r.returncode == 1 and "cannot hold that back" in r.stderr, r.stdout + r.stderr


def test_code_that_sets_no_weights_says_so(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("print('done')")
    r = subprocess.run([sys.executable, "-m", "subnetlint", "dry-run", str(f)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "ended without setting weights" in r.stderr
