"""After a release: the package from PyPI, in an environment that holds nothing else of ours. Two parts: ``live`` and ``node``."""
import os
import subprocess
import sys
import tempfile
import time

import subnetlint
from subnetlint import btcli
from subnetlint.chain import Client, fetch_metagraph

V10 = "c.set_weights(w, N, [1, 2, 3], [3.0, 2.0, 1.0])"
V11 = "c.execute(bt.SetWeights(netuid=N, weights={1: 3.0, 2: 2.0, 3: 1.0}), w)"
bad = []


def run(case, words, want, code=0, **kw):
    t0 = time.time()
    r = subprocess.run([sys.executable, "-m", "subnetlint"] + words, capture_output=True, text=True, timeout=300, **kw)
    out = r.stdout + r.stderr
    ok = r.returncode == code and want in " ".join(out.split())
    line = next((x for x in out.split("\n") if want[:25] in x), out[-600:])
    print("%s %s: subnetlint %s\n     %.1f s, ends with %d: %s" % ("ok  " if ok else "FAIL", case, " ".join(words), time.time() - t0, r.returncode, line.strip()[:300]), flush=True)
    if not ok:
        bad.append(case)
        print(out[-1500:], flush=True)
    return out


def hp(n, name, value):
    return ["forecast", "btcli", "hparams", "set", "--netuid", str(n), "--name", name, "--value", value]


def live():
    from importlib.metadata import version

    import bittensor as bt
    print("subnetlint", version("subnetlint"), "with bittensor", version("bittensor"), "from site-packages:", "site-packages" in subnetlint.__file__, flush=True)
    if version("subnetlint") != "0.7.0" or "site-packages" not in subnetlint.__file__:
        raise SystemExit("not the published package")
    c = Client()
    off = hidden = None
    for n in (1, 4, 5, 8, 10, 11, 13, 19, 27, 51, 64, 80):
        m = fetch_metagraph(n, client=c)
        if off is None and m.params.liquid_alpha is False and m.params.consensus_mode == "yuma":
            off = n
        if hidden is None and m.params.consensus_mode == "yuma" and btcli.hidden_weights(c, n, c.head()[0]):
            hidden = n
        if off and hidden:
            break
    print("liquid alpha is off on subnet %s, weights are hidden on subnet %s" % (off, hidden), flush=True)
    run("alpha without liquid alpha", hp(off, "alpha_low", "0.6"), "only while liquid alpha is on", code=1)
    run("consensus while weights are hidden", hp(hidden, "epoch_consensus", "Null"), "committed weights wait to be revealed")
    folder = tempfile.mkdtemp()
    w = bt.Wallet(name="throwaway", hotkey="throwaway", path=folder)
    w.create_new_coldkey(use_password=False, overwrite=True)
    w.create_new_hotkey(use_password=False, overwrite=True)
    m = fetch_metagraph(1, client=c)
    uid = max((u for u in range(m.n) if m.validator_permit[u]), key=lambda u: m.stake[u])
    v = os.path.join(folder, "validator.py")
    with open(v, "w") as fh:
        fh.write("import bittensor as bt\nN = 1\nw = bt.Wallet(name='throwaway', hotkey='throwaway', path=%r)\nc = bt.Subtensor('finney')\n%s\n"
                 % (folder, V11 if version("bittensor").startswith("11") else V10))
    run("dry-run", ["dry-run", "--uid", str(uid), v], "Nothing was sent")


def node():
    """An epoch the owner asked for, shortly before the regular one: which block is named, and does the chain open in it?"""
    from nothing_sent import Setup
    s = Setup("ws://127.0.0.1:9944", tempfile.mkdtemp())
    url, sub, n = "http://127.0.0.1:9944", s.c.substrate, s.netuid
    c = Client(url)
    s.sudo("sudo_set_commit_reveal_weights_enabled", {"netuid": n, "enabled": False})
    s.sudo("sudo_set_admin_freeze_window", {"window": 80})          # the epoch then comes 80 blocks after it was asked for

    def value(item):
        x = sub.query("SubtensorModule", item, [n])
        return int(getattr(x, "value", x) or 0)
    while not 85 <= value("LastEpochBlock") + 360 - sub.get_block_number(None) <= 110:
        time.sleep(0.1)
    s.send(s.w.coldkey, "SubtensorModule", "trigger_epoch", {"netuid": n})
    asked, regular = value("PendingEpochAt"), value("LastEpochBlock") + 360
    print("the owner's epoch comes in block %d, the regular one was due in %d" % (asked, regular), flush=True)
    while c.head()[1] < asked - 78:                                 # forecast reads the last block that is final, a few behind the newest
        time.sleep(0.1)
    words = hp(n, "bonds_penalty", "0.5")
    run("after an epoch the owner asked for", words + ["--network", url], "refuses this until block %d," % asked)
    while sub.get_block_number(None) < asked - 1:
        time.sleep(0.02)
    r = sub.submit_extrinsic(sub.create_signed_extrinsic(call=sub.compose_call("AdminUtils", "sudo_set_bonds_penalty", {"netuid": n, "bonds_penalty": 32768}), keypair=s.w.coldkey),
                             wait_for_inclusion=True)
    b = sub.get_block_number(r.block_hash)
    print("sent then: block %d, accepted: %s, before the block 0.6.0 would have named (%d): %s" % (b, r.is_success, regular, b < regular), flush=True)
    if not (r.is_success and asked <= b < regular):
        bad.append("the chain")


part = sys.argv[1]
sys.argv = sys.argv[:1]
{"live": live, "node": node}[part]()
print("RESULT " + ("all as it should be" if not bad else "not right: " + ", ".join(bad)))
raise SystemExit(1 if bad else 0)
