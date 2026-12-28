"""Owners' real changes of the emission split, against what btcli.py says about them.

All of them were accepted by the chain, so ``acceptance`` must say yes on the state one block earlier. And the split before and
after says whether one part was set and the others rescaled in proportion, as ``btcli subnets emission set-value`` does it.
Reads an archive node:  python tools/ownertest.py docs/data/miners-share-2026-12-24.csv out.csv
"""
import csv
import os
import sys
import time

from subnetlint import btcli
from subnetlint.chain import DEFAULTS, Client, dec_int, dec_param, dec_vec, netuid_key
from subnetlint.model import Metagraph, Params

PAUSE = 1.5                                 # seconds between two changes: the public node limits how often one may ask


def split_of(raw):
    return [float(x) / 2.0 ** 64 for x in dec_vec(raw or bytes.fromhex(DEFAULTS["SubnetEmissionWeights"]), 8)]


def one(c, n, block, before, after):
    split = netuid_key("SubnetEmissionWeights", n)
    raw = c.query([netuid_key(i, n) for i in ("Tempo", "LastEpochBlock", "PendingEpochAt")] + [split] + btcli.limit_keys(n, btcli.EMISSION), before)
    tempo, last, pending, was = raw[:4]
    m = Metagraph.__new__(Metagraph)                        # only what acceptance looks at
    m.block, m.params = block - 1, Params(tempo=dec_param("Tempo", tempo, 2))
    m.last_epoch, m.pending_epoch = dec_int(last, 8), dec_int(pending, 8) or None
    lim = btcli.read_limits(raw[4:])
    got = btcli.acceptance(m, btcli.EMISSION, lim)
    a, b = split_of(was), split_of(c.query([split], after)[0])
    one_part = [s for k, s in enumerate(btcli.SLOTS) if abs(a[k] - b[k]) > 1e-9 and sum(b) <= sum(a) + 1e-9 and
                max(abs(x - y) for x, y in zip(btcli.rescale(a, k, b[k]), b)) < 1e-6]
    return [n, block, got["now"], got["from_block"], lim["last"], lim["blocks"], m.last_epoch + m.params.tempo - block, "/".join(one_part)] + [
        round(x, 6) for x in a + b]


def main(source, out):
    with open(source) as fh:
        cases = sorted({(int(r["netuid"]), int(r["change_block"])) for r in csv.DictReader(fh)})
    head = ["netuid", "change_block", "accepted_says_subnetlint", "from_block", "owner_changed_before", "pause", "blocks_to_epoch", "one_part_set"] + [
        s + x for x in ("_before", "_after") for s in btcli.SLOTS]
    done = {}
    if os.path.exists(out):                                 # a run that was cut off goes on where it stopped
        with open(out) as fh:
            done = {(int(r[0]), int(r[1])): r for r in list(csv.reader(fh))[1:]}
    c = Client("archive")
    blocks = sorted({b - k for _, b in cases for k in (0, 1)})
    at = dict(zip(blocks, c.call("chain_getBlockHash", [blocks])))          # all of them in one request
    for n, b in cases:
        if (n, b) in done:
            continue
        done[n, b] = [str(x) for x in one(c, n, b, at[b - 1], at[b])]
        with open(out, "w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(head)
            w.writerows(done[k] for k in cases if k in done)
        time.sleep(PAUSE)
    rows = [done[k] for k in cases]
    print("%d changes the chain accepted; the check says yes to %d" % (len(rows), sum(r[2] == "True" for r in rows)))
    print("as one part set and the others rescaled: %d" % sum(bool(r[7]) for r in rows))
    for r in rows:
        if r[2] != "True":
            print("  no:", r[:7])


if __name__ == "__main__":
    main(*sys.argv[1:3])
