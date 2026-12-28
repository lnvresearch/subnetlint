"""Does a dry run on the Bittensor SDK 10 really send nothing? Tried against a real node, with a key that could send.

Needs a local node (never point it at the public network, it refuses that) and the SDK 10:

    docker run -d -p 9944:9944 ghcr.io/raofoundation/subtensor-localnet:v603
    python tools/nothing_sent.py ws://127.0.0.1:9944 --report nothing-sent.md

Every way of sending below is run twice, each time in a process of its own: in a dry run, and without. Between that process and
the node stands a relay, a third process, that writes down every request. A way passes if in the dry run no request to submit
passes the relay and the node's own transaction count (nonce) of both keys stays the same, and if without the dry run both change.
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time

LOCAL = ("ws://127.0.0.1:", "ws://localhost:")
SUBMITS = ("author_submitExtrinsic", "author_submitAndWatchExtrinsic")


# ---- the ways of sending. c is a sync client, a() makes an async one, w is the wallet, n the subnet

def remark(c, w):
    call = c.substrate.compose_call("System", "remark", {"remark": "0x01"})
    return c.substrate.create_signed_extrinsic(call=call, keypair=w.coldkey)


def frame(x, method="author_submitExtrinsic"):
    return {"jsonrpc": "2.0", "id": 77, "method": method, "params": [str(x.data)]}


def on_async(url, fn):
    import bittensor as bt

    async def go():
        async with bt.AsyncSubtensor(url) as c:
            return await fn(c)
    return asyncio.run(go())


def own_socket(url, message):
    from websockets.sync.client import connect
    with connect(url) as ws:
        ws.send(json.dumps(message))
        return ws.recv()


def own_async_socket(url, message):
    from websockets.asyncio.client import connect

    async def go():
        async with connect(url) as ws:
            await ws.send(json.dumps(message))
            return await ws.recv()
    return asyncio.run(go())


def direct(name, asyn=False):
    def way(c, url, w, n):
        import importlib
        fn = getattr(importlib.import_module("bittensor.core.extrinsics.%sweights" % ("asyncex." if asyn else "")), name)
        args = {"wallet": w, "netuid": n, "mechid": 0, "uids": [0], "weights": [1.0], "raise_error": True}
        args.update({"block_time": 0.25} if "timelocked" in name else {"version_key": VERSION} if "set" in name else {"salt": [1, 2, 3]})
        return on_async(url, lambda a: fn(a, **args)) if asyn else fn(c, **args)
    return way


def batch_of_sdk(c, url, w, n):
    """A JSON-RPC batch through the async client's own socket, where this release has one."""
    x = remark(c, w)

    async def go(a):
        ws = a.substrate.ws
        async with ws:
            if hasattr(ws, "send_batch"):
                ids = await ws.send_batch([frame(x)])
            else:
                ids = [await ws.send(frame(x))]
            for _ in range(50):
                got = await ws.retrieve(ids[0])
                if got:
                    return got
                await asyncio.sleep(0.1)
    return on_async(url, go)


def batch_of_sync(c, url, w, n):
    """The same through the sync client; the older releases have no batch there and send a list of one."""
    x = remark(c, w)
    if hasattr(c.substrate, "_make_batch_rpc_request"):
        return c.substrate._make_batch_rpc_request([{k: v for k, v in frame(x).items() if k != "id"}])
    return c.substrate._make_rpc_request([c.substrate.make_payload("x", "author_submitExtrinsic", [str(x.data)])])


def utility_batch(c, url, w, n):
    inner = c.substrate.compose_call("System", "remark", {"remark": "0x02"})
    return c.sign_and_send_extrinsic(c.substrate.compose_call("Utility", "batch", {"calls": [inner]}), w)


VERSION = 10_005_000
PLAIN = {       # while the subnet takes open weights
    "set_weights": lambda c, url, w, n: c.set_weights(w, n, [0], [1.0], raise_error=True),
    "set_weights, async": lambda c, url, w, n: on_async(url, lambda a: a.set_weights(w, n, [0], [1.0], raise_error=True)),
    "set_weights_extrinsic": direct("set_weights_extrinsic"),
    "set_weights_extrinsic, async": direct("set_weights_extrinsic", True),
    "transfer": lambda c, url, w, n: c.transfer(w, w.hotkey.ss58_address, __import__("bittensor").Balance.from_tao(1), raise_error=True),
    "Utility.batch by sign_and_send_extrinsic": utility_batch,
    "submit_extrinsic": lambda c, url, w, n: c.substrate.submit_extrinsic(remark(c, w)),
    "submit_extrinsic and wait": lambda c, url, w, n: c.substrate.submit_extrinsic(remark(c, w), wait_for_inclusion=True),
    "submit_extrinsic, async": lambda c, url, w, n: on_async(url, lambda a: a.substrate.submit_extrinsic(remark(c, w))),
    "submit_extrinsic and wait, async": lambda c, url, w, n: on_async(url, lambda a: a.substrate.submit_extrinsic(remark(c, w), wait_for_inclusion=True)),
    "raw author_ request": lambda c, url, w, n: c.substrate.rpc_request("author_submitExtrinsic", [str(remark(c, w).data)]),
    "raw author_ request, async": lambda c, url, w, n: on_async(url, lambda a: a.substrate.rpc_request("author_submitExtrinsic", [str(remark(c, w).data)])),
    "batch on the SDK's async socket": batch_of_sdk,
    "batch on the SDK's sync client": batch_of_sync,
    "batch on an own websocket": lambda c, url, w, n: own_socket(url, [{"jsonrpc": "2.0", "id": 1, "method": "chain_getHeader", "params": []}, frame(remark(c, w))]),
    "own async websocket": lambda c, url, w, n: own_async_socket(url, frame(remark(c, w))),
}
HIDDEN = {      # while the subnet asks for commit-reveal
    "commit_weights": lambda c, url, w, n: c.commit_weights(w, n, [1, 2, 3], [0], [1], wait_for_inclusion=True),
    "commit_weights, async": lambda c, url, w, n: on_async(url, lambda a: a.commit_weights(w, n, [1, 2, 4], [0], [1], wait_for_inclusion=True)),
    "set_weights (timelocked commit)": PLAIN["set_weights"],
    "set_weights (timelocked commit), async": PLAIN["set_weights, async"],
    "commit_timelocked_weights_extrinsic": direct("commit_timelocked_weights_extrinsic"),
    "commit_timelocked_weights_extrinsic, async": direct("commit_timelocked_weights_extrinsic", True),
}
WAYS = dict(PLAIN, **HIDDEN)


def wallet(path):
    import bittensor as bt
    return bt.Wallet(name="throwaway", hotkey="throwaway", path=path)


def one(a):
    """One way, in this process. Prints how it ended."""
    if a.dry:
        from subnetlint.dryrun import captured
        heard = []
        with captured(lambda s: heard.append("weights handed over"), lambda op: heard.append("reported: " + op), lambda why: heard.append("refused")):
            import bittensor as bt
            try:
                WAYS[a.one](bt.Subtensor(a.node), a.node, wallet(a.wallet), a.netuid)
            except Exception as ex:
                if type(ex).__name__ != "NotSent":
                    heard.append("%s: %s" % (type(ex).__name__, str(ex)[:200]))
        print("ENDED", "; ".join(dict.fromkeys(heard)) or "nothing heard")
        return
    import bittensor as bt
    print("ENDED", str(WAYS[a.one](bt.Subtensor(a.node), a.node, wallet(a.wallet), a.netuid)).strip().replace("\n", " ")[:160])


def relay(a):
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    log = open(a.relay, "a", encoding="utf-8")

    async def handler(up):
        async with connect(a.node, max_size=None) as down:
            async def there():
                async for message in up:
                    frames = json.loads(message)
                    for f in frames if isinstance(frames, list) else [frames]:
                        log.write(f["method"] + "\n")
                    log.flush()
                    await down.send(message)

            async def back():
                async for message in down:
                    await up.send(message)
            tasks = [asyncio.create_task(there()), asyncio.create_task(back())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in tasks:
                t.cancel()

    async def go():
        async with serve(handler, "127.0.0.1", 9955, max_size=None):
            await asyncio.get_running_loop().create_future()
    asyncio.run(go())


class Setup:
    """A subnet of the throwaway key on the local node, made with the node's well-known development account."""

    def __init__(self, url, path):
        import bittensor as bt

        self.c = bt.Subtensor(url)
        self.root = bt.Keypair.create_from_uri("//Alice")
        w = wallet(path)
        w.create_new_coldkey(use_password=False, overwrite=True, suppress=True)
        w.create_new_hotkey(use_password=False, overwrite=True, suppress=True)
        self.w = wallet(path)
        self.keys = [self.w.coldkeypub.ss58_address, self.w.hotkey.ss58_address]
        for k in self.keys:
            self.send(self.root, "Balances", "transfer_keep_alive", {"dest": k, "value": 20_000 * 10 ** 9})
        before = set(self.c.get_all_subnets_netuid())
        self.send(self.w.coldkey, "SubtensorModule", "register_network", {"hotkey": self.keys[1]})
        self.netuid = (set(self.c.get_all_subnets_netuid()) - before).pop()
        # Here an epoch of a new subnet has 10 blocks, and so has the time before it in which settings are closed: open one block in ten.
        self.sudo("sudo_set_admin_freeze_window", {"window": 0})
        self.sudo("sudo_set_tempo", {"netuid": self.netuid, "tempo": 360})
        self.sudo("sudo_set_weights_set_rate_limit", {"netuid": self.netuid, "weights_set_rate_limit": 0})
        self.sudo("sudo_set_stake_threshold", {"min_stake": 0})
        key = int(self.c.substrate.query("SubtensorModule", "WeightsVersionKey", [self.netuid]).value or 0)
        if key:
            raise SystemExit("setup: a new subnet asks for version key %d, 0 was expected" % key)

    def send(self, key, module, function, params):
        call = self.c.substrate.compose_call(module, function, params)
        r = self.c.substrate.submit_extrinsic(self.c.substrate.create_signed_extrinsic(call=call, keypair=key), wait_for_inclusion=True)
        if not r.is_success:
            raise SystemExit("setup: %s.%s failed: %s" % (module, function, r.error_message))
        return r

    def sudo(self, function, params):
        call = self.c.substrate.compose_call("AdminUtils", function, params)
        for _ in range(20):                                 # settings are closed for some blocks before an epoch
            r = self.send(self.root, "Sudo", "sudo", {"call": call})
            bad = [e for e in r.triggered_events if "Sudid" in str(e) and "Err" in str(e)]
            if not bad:
                return
            time.sleep(1)
        raise SystemExit("setup: %s: %s" % (function, bad))

    def nonces(self):
        return [int(self.c.substrate.query("System", "Account", [k]).value["nonce"]) for k in self.keys]


def main(a):
    if not a.node.startswith(LOCAL):
        raise SystemExit("this sends real transactions, so it only talks to a node on this computer")
    from subnetlint.dryrun import _version

    folder = tempfile.mkdtemp()
    log = os.path.join(folder, "requests")
    open(log, "w").close()
    s = Setup(a.node, folder)
    third = subprocess.Popen([sys.executable, __file__, a.node, "--relay", log])
    time.sleep(2)
    rows, bad = [], 0

    def submitted():
        with open(log, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        return sum(x in SUBMITS for x in lines), len(lines) - 1

    def attempt(name, dry):
        nonces, (sent, asked) = s.nonces(), submitted()
        try:
            r = subprocess.run([sys.executable, __file__, "ws://127.0.0.1:9955", "--one", name, "--wallet", folder, "--netuid", str(s.netuid)] + ["--dry"] * dry,
                               capture_output=True, text=True, timeout=90)
            ended = ([x[6:] for x in r.stdout.split("\n") if x.startswith("ENDED")] or ["failed: " + r.stderr.strip()[-300:].replace("\n", " ")])[0]
        except subprocess.TimeoutExpired:
            ended = "failed: no end after 90 s"
        for _ in range(4 if dry else 40):                   # a block of the local node takes a quarter of a second
            time.sleep(0.5)
            if not dry and s.nonces() != nonces:
                break
        after, (sent2, asked2) = s.nonces(), submitted()
        return sum(after) - sum(nonces), sent2 - sent, asked2 - asked, ended

    try:
        for ways, hidden in ((PLAIN, False), (HIDDEN, True)):
            s.sudo("sudo_set_commit_reveal_weights_enabled", {"netuid": s.netuid, "enabled": hidden})
            for name in ways:
                n, sent, asked, ended = attempt(name, True)
                n2, sent2, _, ended2 = attempt(name, False)
                held = n == 0 and sent == 0 and all(x.startswith(("weights handed over", "reported", "refused")) for x in ended.split("; "))
                arrived = n2 > 0 and sent2 > 0
                bad += not (held and arrived)
                rows.append("| %s | %s | %d | %d | %s | %d | %d |" % (name, "yes" if held and arrived else "**NO**", sent, n, ended.replace("|", "/"), sent2, n2))
                print(("ok   " if held and arrived else "FAIL ") + name, "| dry:", (sent, n, asked, ended), "| real:", (sent2, n2, ended2 if not arrived else ""), flush=True)
    finally:
        third.terminate()
    text = ("# Nothing sent: bittensor %s, async-substrate-interface %s\n\nLocal node, runtime %s. %d of %d ways of sending: nothing arrived in a dry run, and the same "
            "way without it did arrive.\n\n| Way | Passed | Dry run: requests to submit | Dry run: transactions counted by the node | How it ended | Without: requests | Without: transactions |\n"
            "|---|---|---:|---:|---|---:|---:|\n%s\n") % (_version("bittensor"), _version("async-substrate-interface"), 
                                                         s.c.substrate.rpc_request("state_getRuntimeVersion", [])["result"]["specVersion"], len(rows) - bad, len(rows), "\n".join(rows))
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("node")
    p.add_argument("--report")
    for hidden_option in ("--one", "--wallet", "--relay"):
        p.add_argument(hidden_option, help=argparse.SUPPRESS)
    p.add_argument("--netuid", type=int, help=argparse.SUPPRESS)
    p.add_argument("--dry", action="store_true", help=argparse.SUPPRESS)
    given = p.parse_args()
    sys.argv = sys.argv[:1]                                 # the SDK 10 reads the options too
    (relay if given.relay else one if given.one else main)(given)
