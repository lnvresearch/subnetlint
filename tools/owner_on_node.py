"""Does the chain do with an owner's command what ``subnetlint forecast btcli ...`` says? Asked of a real node.

Needs a local node (it refuses any other), the SDK 10 in this environment, and a btcli of the SDK 11 in another one:

    docker run -d -p 9944:9944 ghcr.io/raofoundation/subtensor-localnet:v603
    python tools/owner_on_node.py http://127.0.0.1:9944 --btcli other-env/bin/btcli --out owner-on-node.csv

Part 1: whole commands. The real btcli runs the line. If it refuses before it sends, the same change is sent to the chain without it.
Part 2: one change per block, across the freeze before an epoch, across an epoch the owner asked for, and across the end of both pauses.
Each time we look up the block the transaction ran in, give our check the state one block earlier, and compare yes or no, the reason, and,
if the chain took the change, the value it stored.
"""
import argparse
import csv
import os
import subprocess
import sys
import tempfile
import time

ONE = 2 ** 64 - 1
TEMPO = 100                                 # blocks; a new subnet has 360, which would only make this slower
WHY = {"the owner changed": "TxRateLimitExceeded", "the chain takes no": "AdminActionProhibitedDuringWeightsWindow", "the consensus cannot": "InvalidValue"}
TAKEN = ("first change", "no pause", "outside")          # cases in which the chain has to say yes, or the test shows nothing
KEY = ("BadOrigin", "NotSubnetOwner")       # what the chain says to a key that may not do this


class Bench:
    def __init__(self, url, btcli_program, folder):
        import bittensor as bt
        from nothing_sent import Setup

        from subnetlint.chain import Client
        self.ws, self.program, self.folder = url.replace("http", "ws", 1), btcli_program, folder
        self.s = Setup(self.ws, folder)
        self.sub, self.n = self.s.c.substrate, self.s.netuid
        self.c = Client(url)
        self.owner = self.s.w.coldkey
        other = bt.Wallet(name="stranger", hotkey="stranger", path=folder)
        other.create_new_coldkey(use_password=False, overwrite=True, suppress=True)
        other.create_new_hotkey(use_password=False, overwrite=True, suppress=True)
        self.stranger = other.coldkey
        self.s.send(self.s.root, "Balances", "transfer_keep_alive", {"dest": other.coldkeypub.ss58_address, "value": 1000 * 10 ** 9})
        self.rows = []

    # -- the chain
    def top(self):
        return int(self.c.call("chain_getHeader")["number"], 16)

    def hash(self, block):
        return self.c.call("chain_getBlockHash", [block])

    def wait_for(self, block):
        while self.top() < block:
            time.sleep(0.03)

    def last_epoch(self):
        last = self.sub.query("SubtensorModule", "LastEpochBlock", [self.n])
        return int(getattr(last, "value", last))

    def to_epoch(self):
        return self.last_epoch() + TEMPO - self.top()

    def root(self, function, **params):
        self.s.sudo(function, params)

    def compose(self, function, params, module="AdminUtils"):
        return self.sub.compose_call(module, function, dict(params, netuid=self.n))

    def send(self, call, key, nonce):
        self.sub.submit_extrinsic(self.sub.create_signed_extrinsic(call=call, keypair=key, nonce=nonce))

    def nonce(self, key):
        return int(self.sub.query("System", "Account", [key.ss58_address]).value["nonce"])

    def ran(self, key, first, last):
        """Everything this key signed in these blocks: (block, "" or the chain's error)."""
        from async_substrate_interface.sync_substrate import ExtrinsicReceipt
        out = []
        if last - first > 200:
            raise SystemExit("blocks %d to %d: the node no longer has the state of all of them" % (first, last))
        for b in range(first, last + 1):
            h = self.hash(b)
            for i, x in enumerate(self.c.call("chain_getBlock", [h])["block"]["extrinsics"]):
                if key.public_key.hex() in x:
                    r = ExtrinsicReceipt(self.sub, block_hash=h, block_number=b, extrinsic_idx=i)
                    out.append((b, "" if r.is_success else r.error_message["name"]))
        return out

    # -- our answer, from the state before the block
    def ours(self, line, block):
        from subnetlint import btcli
        from subnetlint.chain import fetch_metagraph
        from subnetlint.forecast import check_settings
        at = self.hash(block - 1)
        try:
            order = btcli.parse([line])
            m = fetch_metagraph(self.n, client=self.c, at=at)
            settings = order.settings(m)
            check_settings(m, settings)
        except ValueError as ex:
            return False, str(ex), []
        got = btcli.ask(self.c, m, order, at)
        return got["now"], "; ".join(got["why"]) or btcli.describe(got), settings

    def stored(self, settings, block):
        from subnetlint.chain import fetch_metagraph
        m = fetch_metagraph(self.n, client=self.c, at=self.hash(block))
        for name, want in settings:
            got = m.emission_split if name == "emission_split" else getattr(m.params, name)
            same = max(abs(a - b) for a, b in zip(got, want)) < 1e-9 if name == "emission_split" else got == want
            if not same:
                return "no: %s is %s, we said %s" % (name, got, want)
        return "yes"

    def row(self, part, case, line, via, block, error, now, why, value):
        if case.startswith("wrong key"):
            agree = error in KEY and "owner's key has to sign" in why
        else:
            agree = now == (not error) and value in ("", "yes")
            agree = agree and all(error == e for start, e in WHY.items() if not now and why.startswith(start))
        self.rows.append([part, case, line, via, block, "accepted" if not error else error, "yes" if now else "no", why, value, "yes" if agree else "NO"])
        if part == "command" or not agree:
            print("ok  " if agree else "FAIL", case, "|", line, "| btcli:", via[:15], "| block", block, "chain:", error or "accepted", "| ours:", "yes" if now else "no, " + why[:110],
                  "| stored: " + value if value else "", flush=True)

    def command(self, case, line, function, params, stranger=False):
        """Part 1. ``case`` starts with the word that has to be in our reason, if we say no."""
        key, name = (self.stranger, "stranger") if stranger else (self.owner, "throwaway")
        line = line.replace("--netuid N", "--netuid %d" % self.n)
        while not case.startswith("inside the freeze") and self.to_epoch() < 40:
            time.sleep(0.2)
        start, nonce = self.top() + 1, self.nonce(key)
        r = subprocess.run([self.program] + line.split()[1:] + ["--network", self.ws, "--wallet", name, "--wallet-hotkey", name, "--wallet-path", self.folder,
                                                                 "--yes", "--no-mev-shield", "--json"], capture_output=True, text=True, timeout=120,
                           env=dict(os.environ, BTCLI_CONFIG=os.path.join(self.folder, "btcli.yml"), HOME=self.folder, NO_COLOR="1"))
        via = "sent it"
        if self.nonce(key) == nonce:
            via = "did not send it: " + " ".join((r.stdout + r.stderr).split())[-300:]
            start = self.top() + 1
            self.send(self.compose(function, params), key, nonce)
            for _ in range(100):
                if self.nonce(key) > nonce:
                    break
                time.sleep(0.1)
        ran = self.ran(key, start, self.top())
        if len(ran) != 1:
            raise SystemExit("%s: %d transactions found, 1 expected. btcli said: %s" % (line, len(ran), (r.stdout + r.stderr)[-1500:]))
        block, error = ran[0]
        if error and case.startswith(TAKEN):
            raise SystemExit("%s, %s: the chain said %s" % (case, line, error))
        now, why, settings = self.ours(line, block)
        self.row("command", case, line, via, block, error, now, why, "" if error else self.stored(settings, block))
        return block, error, why

    def sweep(self, case, limit, first, last, make):
        """Part 2: one transaction per block from ``first`` to ``last``."""
        from subnetlint import btcli
        from subnetlint.chain import dec_int, dec_param, netuid_key
        from subnetlint.model import Metagraph, Params
        nonce = self.nonce(self.owner)
        calls = [make(k) for k in range(last - first + 1)]
        for k, b in enumerate(range(first, last + 1)):
            self.wait_for(b - 1)
            self.send(calls[k], self.owner, nonce + k)
        for _ in range(100):
            if self.nonce(self.owner) >= nonce + len(calls):
                break
            time.sleep(0.1)
        ran, seen, taken = self.ran(self.owner, first - 1, self.top()), set(), []
        for block, error in ran:
            if block in seen:                               # a second one in the same block sees the state after the first
                continue
            seen.add(block)
            raw = self.c.query([netuid_key(i, self.n) for i in ("Tempo", "LastEpochBlock", "PendingEpochAt")] + btcli.limit_keys(self.n, limit), self.hash(block - 1))
            m = Metagraph.__new__(Metagraph)                # only what acceptance looks at
            m.block, m.params = block - 1, Params(tempo=dec_param("Tempo", raw[0], 2))
            m.last_epoch, m.pending_epoch = dec_int(raw[1], 8), dec_int(raw[2], 8) or None
            got = btcli.acceptance(m, limit, btcli.read_limits(raw[3:]))
            self.row("block by block", case, "", "not used", block, error, got["now"], "; ".join(got["why"]) + (" (until %d)" % got["from_block"] if not got["now"] else ""), "")
            taken.append((block, not error, got["from_block"]))
        turns = [(a, b) for a, b in zip(taken, taken[1:]) if a[1] != b[1]]
        for a, b in turns:
            if b[1]:                                        # refused, then accepted: the block we named beforehand
                print("     %s: refused in block %d, accepted in block %d; named beforehand: %d" % (case, a[0], b[0], a[2]), flush=True)
        same = sum(r[-1] == "yes" for r in self.rows if r[1] == case)
        print("     %s: blocks %d to %d, %d tried, %d accepted, same answer as ours in %d" % (case, taken[0][0], taken[-1][0], len(taken), sum(t[1] for t in taken), same), flush=True)
        if not {True, False} <= {t[1] for t in taken}:
            raise SystemExit("%s: this was to show both a yes and a no" % case)


def main(a):
    if not a.node.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise SystemExit("this sends real transactions, so it only talks to a node on this computer")
    from subnetlint import btcli
    b = Bench(a.node, a.btcli, tempfile.mkdtemp())
    hp, em = "btcli hparams set --netuid N --name %s --value %s", "btcli subnets emission "
    split = "sudo_set_subnet_emission_weights"

    def parts(*shares):
        whole = [int(x * ONE) for x in shares[:4]]
        return {"uids": [0, 1, 2, 3, 4], "values": whole + [ONE - sum(whole)]}

    def both(case, name, value, function, params, **kw):
        return b.command(case, hp % (name, value), function, params, **kw)

    b.root("sudo_set_tempo", netuid=b.n, tempo=TEMPO)
    b.root("sudo_set_commit_reveal_weights_enabled", netuid=b.n, enabled=False)
    b.root("sudo_set_admin_freeze_window", window=10)       # these two as on the main network; the second is 1 on this node
    b.root("sudo_set_subnet_emission_weights_rate_limit", rate_limit=360)
    lim = btcli.read_limits(b.c.query(btcli.limit_keys(b.n, 21), b.hash(b.top())))
    print("runtime", b.sub.rpc_request("state_getRuntimeVersion", [])["result"]["specVersion"], "limits", lim, flush=True)
    try:
        both("first change", "yuma3_enabled", "true", "sudo_set_yuma3_enabled", {"enabled": True})
        both("inside the pause", "yuma3_enabled", "false", "sudo_set_yuma3_enabled", {"enabled": False})
        both("needs liquid alpha", "alpha_low", "0.6", "sudo_set_alpha_values", {"alpha_low": 39321, "alpha_high": 58982})
        both("first change", "liquid_alpha_enabled", "true", "sudo_set_liquid_alpha_enabled", {"enabled": True})
        both("alpha_low above alpha_high", "alpha_low", "0.95", "sudo_set_alpha_values", {"alpha_low": 62258, "alpha_high": 58982})
        both("first change", "alpha_low", "0.6", "sudo_set_alpha_values", {"alpha_low": 39321, "alpha_high": 58982})
        both("inside the pause, which alpha_low and alpha_high share", "alpha_high", "0.95", "sudo_set_alpha_values", {"alpha_low": 39321, "alpha_high": 62258})
        both("first change", "alpha_sigmoid_steepness", "1500", "sudo_set_alpha_sigmoid_steepness", {"steepness": 1500})
        both("first change", "bonds_penalty", "0.5", "sudo_set_bonds_penalty", {"bonds_penalty": 32768})
        both("above the owner's limit", "bonds_moving_avg", "0.98", "sudo_set_bonds_moving_average", {"bonds_moving_average": 980000})
        both("first change", "bonds_moving_avg", "0.95", "sudo_set_bonds_moving_average", {"bonds_moving_average": 950000})
        both("below one epoch", "activity_cutoff_factor", "500", "sudo_set_activity_cutoff_factor", {"factor_milli": 500})
        both("first change", "activity_cutoff_factor", "2500", "sudo_set_activity_cutoff_factor", {"factor_milli": 2500})
        both("first change", "epoch_consensus", "Null", "sudo_set_epoch_consensus", {"mode": "Null"})
        b.root("sudo_set_epoch_consensus", netuid=b.n, mode="Yuma")

        b.command("owner above 33%", em + "set --netuid N --owner 40% --validator 30% --miner 30%", split, parts(0, 0, 0.4, 0.3))
        b.command("validators above 50%", em + "set --netuid N --owner 10% --validator 60% --miner 30%", split, parts(0, 0, 0.1, 0.6))
        b.command("first change", em + "set --netuid N --owner 10% --validator 45% --miner 45%", split, parts(0, 0, 0.1, 0.45))
        b.command("inside the pause", em + "set-value --netuid N --slot miner --value 50%", split, parts(0, 0, 0.09, 0.41))
        b.root("sudo_set_subnet_emission_weights_rate_limit", rate_limit=0)
        b.command("no pause", em + "set-value --netuid N --slot miner --value 50%", split, parts(0, 0, 0.09, 0.41))
        b.command("no pause", em + "increase --netuid N --slot burn --by 5%", split, parts(0.05, 0, 0.09, 0.4))
        b.command("no pause", em + "decrease --netuid N --slot owner --by 3%", split, parts(0.05, 0, 0.06, 0.4))
        b.root("sudo_set_subnet_emission_weights_rate_limit", rate_limit=360)

        both("only root", "kappa", "0.6", "sudo_set_kappa", {"kappa": 39321})
        both("only root", "weights_rate_limit", "50", "sudo_set_weights_set_rate_limit", {"weights_set_rate_limit": 50})
        b.root("sudo_set_owner_hparam_rate_limit", epochs=0)
        both("wrong key", "yuma3_enabled", "false", "sudo_set_yuma3_enabled", {"enabled": False}, stranger=True)
        both("wrong key", "bonds_penalty", "0.4", "sudo_set_bonds_penalty", {"bonds_penalty": 26214}, stranger=True)

        b.root("sudo_set_admin_freeze_window", window=60)   # btcli needs some seconds, and ten blocks here are two and a half
        for _ in range(4):
            last = b.last_epoch()
            b.wait_for(last + TEMPO - 59 if b.top() < last + TEMPO - 59 else last + 2 * TEMPO - 59)
            if both("inside the freeze", "bonds_penalty", "0.6", "sudo_set_bonds_penalty", {"bonds_penalty": 39321})[1]:
                break
        else:
            raise SystemExit("the freeze was never met")
        b.root("sudo_set_admin_freeze_window", window=10)
        both("outside pause and freeze", "yuma3_enabled", "false", "sudo_set_yuma3_enabled", {"enabled": False})

        b.root("sudo_set_commit_reveal_weights_enabled", netuid=b.n, enabled=True)
        r = b.s.c.set_weights(b.s.w, b.n, [0], [1.0], raise_error=True)
        print("     a hidden commit of weights:", str(r).replace("\n", " ")[:120], flush=True)
        both("hidden weights wait", "epoch_consensus", "Null", "sudo_set_epoch_consensus", {"mode": "Null"})
        b.root("sudo_set_commit_reveal_weights_enabled", netuid=b.n, enabled=False)

        def penalty(k):
            return b.compose("sudo_set_bonds_penalty", {"bonds_penalty": 20000 + k})
        t = b.top() + 5
        b.sweep("an epoch and its freeze", 14, t, t + TEMPO + 15, penalty)
        while True:                                         # the owner may not ask for an epoch shortly before one
            b.send(b.sub.compose_call("SubtensorModule", "trigger_epoch", {"netuid": b.n}), b.owner, b.nonce(b.owner))
            t = b.top()
            b.wait_for(t + 3)
            pending = b.sub.query("SubtensorModule", "PendingEpochAt", [b.n])
            if int(getattr(pending, "value", pending) or 0):
                break
            b.wait_for(t + 15)
        b.sweep("an epoch the owner asked for", 14, b.top() + 2, b.top() + 22, penalty)

        b.root("sudo_set_owner_hparam_rate_limit", epochs=2)
        for case, limit, pause, make in (
                ("the end of the pause of two epochs", 14, 2 * TEMPO, penalty),
                ("the end of the pause for the emission", 39, 360, lambda k: b.compose(split, parts(0, 0, 0.1, 0.3 + k / 1000)))):
            last = btcli.read_limits(b.c.query(btcli.limit_keys(b.n, limit), b.hash(b.top())))["last"]
            end = max(last + pause, b.top() + 12)
            if end > last + pause:                          # the last change is too long ago: make a new one, outside the freeze
                for _ in range(200):
                    b.send(make(100), b.owner, b.nonce(b.owner))
                    b.wait_for(b.top() + 3)
                    new = btcli.read_limits(b.c.query(btcli.limit_keys(b.n, limit), b.hash(b.top())))["last"]
                    if new != last:
                        break
                else:
                    raise SystemExit("%s: no change was accepted" % case)
                end = new + pause
            b.wait_for(end - 14)
            b.sweep(case, limit, end - 12, end + 12, make)
    finally:
        with open(a.out, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["part", "case", "command", "btcli", "block", "chain", "ours", "our_reason", "stored_as_we_said", "agree"])
            w.writerows(b.rows)
        bad = [r for r in b.rows if r[-1] != "yes"]
        said = [(r[5] == "accepted") for r in b.rows]
        print("RESULT %d answers compared, %d of the chain yes and %d no; %d differ from ours" % (len(b.rows), sum(said), len(said) - sum(said), len(bad)), flush=True)
        for r in bad:
            print("  differs:", r, flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("node")
    p.add_argument("--btcli", required=True)
    p.add_argument("--out", required=True)
    given = p.parse_args()
    sys.argv = sys.argv[:1]                                 # the SDK 10 reads the options too
    raise SystemExit(main(given))
