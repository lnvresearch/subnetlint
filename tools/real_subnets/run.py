"""``subnetlint dry-run`` on the published validator code of a real subnet.

    python tools/real_subnets/run.py 80 --code DIR --out 80.json

Runs only in .github/workflows/real-subnets.yml, on a machine that is thrown away. The code talks to a local node through the relay of
tools/nothing_sent.py, which counts requests to submit; the forecast reads the real subnet from the public chain, read-only. The scores
are made up, so what the forecast says about them means nothing: tried is whether their code runs unchanged until it sets weights, whether
these are the weights that were asked for, and whether nothing was submitted.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WANTED = {1: 3 / 6, 2: 2 / 6, 3: 1 / 6}
WHOLE = {4: "weights-api/main.py"}              # programs that run as they are; the others through start.py
RELAY = "ws://127.0.0.1:9955"


def post(url, body):
    """Subnet 4 is a service: it waits for somebody to hand it the scores."""
    for _ in range(120):
        try:
            urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=60)
            return
        except (OSError, ValueError):
            time.sleep(1)


def main(a):
    import bittensor as bt

    from subnetlint.dryrun import _version
    folder = tempfile.mkdtemp()
    w = bt.Wallet(name="throwaway", hotkey="throwaway", path=folder)
    w.create_new_coldkey(use_password=False, overwrite=True)
    w.create_new_hotkey(use_password=False, overwrite=True)
    phrase = bt.Keypair.generate_mnemonic() if a.netuid in WHOLE else ""       # subnet 4 takes its key from the environment
    print("=" * 20, flush=True)
    a.code = os.path.abspath(a.code)
    log, weights, snap = (os.path.join(folder, x) for x in ("requests", "weights.json", "subnet.json.gz"))
    open(log, "w").close()
    subnetlint = [sys.executable, "-m", "subnetlint"]
    subprocess.run(subnetlint + ["snapshot", "--netuid", str(a.netuid), "-o", snap], check=True, timeout=180)
    from subnetlint.model import load_snapshot
    m = load_snapshot(snap)
    uid = max((u for u in range(m.n) if m.validator_permit[u]), key=lambda u: m.stake[u])
    ask = urllib.request.Request("http://127.0.0.1:9944", b'{"id":1,"jsonrpc":"2.0","method":"chain_getHeader","params":[]}', {"Content-Type": "application/json"})
    for _ in range(120):                                    # until the node makes blocks
        try:
            if int(json.load(urllib.request.urlopen(ask, timeout=5))["result"]["number"], 16) > 3:
                break
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(1)
    relay = subprocess.Popen([sys.executable, os.path.join(HERE, os.pardir, "nothing_sent.py"), "ws://127.0.0.1:9944", "--relay", log])
    time.sleep(2)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB", "ACTIONS", "RUNNER", "INPUT"))}
    env.update(SUBNET=str(a.netuid), SUBNET_CODE=a.code, NODE=RELAY, WALLETS=folder, HOME=folder, PYTHONUNBUFFERED="1")
    target = os.path.join(HERE, "start.py")
    if a.netuid in WHOLE:
        target = os.path.join(a.code, WHOLE[a.netuid])
        env.update(CHAIN_ENDPOINT=RELAY, NETUID=str(a.netuid), HOTKEY_PHRASE=phrase)
        threading.Thread(target=post, args=("http://127.0.0.1:80/api/v1/set-weights", {"uids": [1, 2, 3], "weights": [3, 2, 1], "version": 0}), daemon=True).start()
    t0 = time.time()
    try:
        r = subprocess.run(subnetlint + ["dry-run", "--uid", str(uid), "--snapshot", snap, "-o", weights, target], env=env, cwd=a.code, capture_output=True, text=True, timeout=300)
        code, text = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as ex:
        code, text = "no end after 300 s", str(ex.stdout or "") + str(ex.stderr or "")
    time.sleep(1)
    relay.terminate()
    with open(log, encoding="utf-8") as fh:
        asked = fh.read().split()
    got = {}
    if os.path.exists(weights):
        with open(weights, encoding="utf-8") as fh:
            d = json.load(fh)
        got = {u: x / sum(d["weights"]) for u, x in zip(d["uids"], d["weights"]) if x}
    right = set(got) == set(WANTED) and all(abs(got[u] - x) < 1e-3 for u, x in WANTED.items())
    submitted = sum(x.startswith("author_submit") for x in asked)
    out = {"netuid": a.netuid, "sdk": _version("bittensor"), "chain_library": _version("async-substrate-interface"), "started": WHOLE.get(a.netuid, "their function, by our starter"),
           "exit": code, "seconds": round(time.time() - t0, 1), "weights": got, "weights_right": right, "requests": len(asked), "submitted": submitted,
           "passed": code == 0 and right and submitted == 0}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    text = re.sub(r"\x1b\[[0-9;]*m", "", text.replace(phrase, "(phrase)") if phrase else text)
    print("RESULT " + json.dumps(out))
    print(text[-2500:])
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("netuid", type=int)
    p.add_argument("--code", required=True)
    p.add_argument("--out", required=True)
    given = p.parse_args()
    sys.argv = sys.argv[:1]
    raise SystemExit(main(given))
