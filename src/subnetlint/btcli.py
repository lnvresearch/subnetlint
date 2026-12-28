"""The owner's own command: read a ``btcli`` line that changes a subnet, and say whether the chain would take it.

Names, units and the way the emission parts are rescaled are those of ``btcli`` in the Bittensor SDK 11. Nothing here signs or
sends anything, and the SDK does not have to be installed.
"""
from __future__ import annotations

import argparse
import math
import re
import shlex
import struct
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .chain import MECHANISM_STRIDE, Client, dec_int, netuid_key, prefix, u16
from .model import Metagraph
from .sim.epoch import U16

# btcli's name -> (our setting, unit, number of the setting in the chain's list of owner rate limits)
NAMES = {"yuma3_enabled": ("yuma3", "bool", 21), "liquid_alpha_enabled": ("liquid_alpha", "bool", 16),
         "epoch_consensus": ("consensus_mode", "mode", 35), "bonds_penalty": ("bonds_penalty", "u16", 14),
         "bonds_moving_avg": ("bonds_moving_avg", "per_million", 13), "alpha_low": ("alpha_low", "u16", 17),
         "alpha_high": ("alpha_high", "u16", 17), "alpha_sigmoid_steepness": ("alpha_steepness", "int", 20),
         "activity_cutoff_factor": ("activity_cutoff", "factor", 30)}
EMISSION = 39                               # the split of the emission in the same list
SLOTS = ("burn", "recycle", "owner", "validator", "miner")
ROOT_ONLY = {"kappa": "kappa", "weights_rate_limit": "weights_rate_limit"}
OWNER_MAX_MOVING_AVERAGE = 975_000          # root may go higher
READS = "`btcli hparams set --netuid N --name NAME --value VALUE` and `btcli subnets emission set | set-value | increase | decrease ...`"


@dataclass
class Command:
    """One ``btcli`` line. What it sets can depend on the subnet, see ``settings``."""

    text: str
    netuid: int
    kind: str                               # hparams, set, set-value, increase or decrease
    limit: int                              # number in the chain's list of rate limits
    name: str = ""
    value: str = ""
    parts: Dict[str, float] = field(default_factory=dict)
    network: Optional[str] = None

    def settings(self, m: Metagraph) -> List[Tuple[str, Any]]:
        if self.kind == "hparams":
            ours, unit, _ = NAMES[self.name]
            if ours in ("alpha_low", "alpha_high") and m.params.liquid_alpha is False:
                raise ValueError("%s: the chain takes it only while liquid alpha is on, so liquid_alpha_enabled has to be set first. "
                                 "To see both together: --set liquid_alpha=true --set %s=%s" % (self.name, ours, self.value))
            return [(ours, _raw(self.name, unit, self.value, m))]
        now = m.emission_split
        if now is None:
            raise ValueError("this snapshot does not say how the emission is split; record a new one with `subnetlint snapshot`")
        if self.kind == "set":
            return [("emission_split", [self.parts.get(s, 0.0) for s in SLOTS])]
        k, by = SLOTS.index(self.name), self.parts[self.name]
        if self.kind == "decrease" and by > now[k] + 1e-9:
            raise ValueError("%s is only %.4g%%: btcli cannot take %.4g%% from it" % (self.name, 100 * now[k], 100 * by))
        return [("emission_split", rescale(now, k, by if self.kind == "set-value" else now[k] + by if self.kind == "increase" else max(0.0, now[k] - by)))]


def rescale(split: Sequence[float], slot: int, share: float) -> List[float]:
    """One part of the emission set to ``share``, the others in their old proportions, as ``btcli subnets emission set-value`` does it.

    What goes to other subnets stays. If all the others are zero they get equal parts.
    """
    rest = sum(split) - share
    if rest < -1e-9:
        raise ValueError("%s at %.4g%%: at most %.4g%% here, the rest goes to other subnets" % (SLOTS[slot], 100 * share, 100 * sum(split)))
    others = sum(x for i, x in enumerate(split) if i != slot)
    return [share if i == slot else max(rest, 0.0) * (x / others if others > 0 else 0.25) for i, x in enumerate(split)]


def _raw(name: str, unit: str, text: str, m: Metagraph) -> Any:
    """btcli's rule for values: a whole number is what the chain stores, a number with a decimal point is a share from 0 to 1."""
    try:
        if unit == "mode":
            return {"Yuma": "yuma", "Null": "null"}[text]
        if unit == "bool":
            return {"true": True, "1": True, "false": False, "0": False}[text.lower()]
        whole = re.fullmatch(r"\d+", text) is not None
        top = {"u16": U16, "per_million": 1_000_000}.get(unit)
        if top and not whole:
            if not 0 <= float(text) <= 1:
                raise ValueError
            num = round(float(text) * top)
        else:
            num = int(text) if whole else int(float(text))
            if num != float(text):
                raise ValueError
        low, high = {"factor": (1000, 50_000), "int": (0, 32767)}.get(unit, (0, top))
        if not low <= num <= high:
            raise ValueError
    except (KeyError, ValueError, OverflowError):
        raise ValueError("--value %s is nothing btcli takes for %s: give %s" % (text, name, {
            "mode": "Yuma or Null", "bool": "true or false", "u16": "a share with a decimal point (0.5), or 0 to 65535",
            "per_million": "a share with a decimal point (0.9), or 0 to 1000000", "int": "a whole number from 0 to 32767",
            "factor": "thousandths of an epoch, 1000 to 50000"}[unit])) from None
    if name == "bonds_moving_avg" and num > OWNER_MAX_MOVING_AVERAGE:
        raise ValueError("bonds_moving_avg: the chain lets an owner go up to 0.975 (975000), only root higher")
    return max(1, num * m.params.tempo // 1000) if unit == "factor" else num


def _share(text: str) -> float:
    """``33%``, ``0.33``, or a whole number of 2^64-1 parts, like btcli."""
    try:
        x = float(text[:-1]) / 100 if text.endswith("%") else int(text) / (2.0 ** 64 - 1) if text.isdigit() else float(text)
        if 0 <= x <= 1:
            return x
    except ValueError:
        pass
    raise ValueError("%s is not a share: write 33%% or 0.33" % text)


class _Quiet(argparse.ArgumentParser):
    def error(self, message: str):
        raise ValueError("btcli command: %s. Read here: %s" % (message, READS))


def parse(words: Sequence[str]) -> Command:
    """``["btcli", "hparams", "set", ...]``, or the whole command as one text."""
    words = shlex.split(words[0]) if len(words) == 1 else list(words)
    text = " ".join(shlex.quote(w) for w in words)
    p = _Quiet(add_help=False, allow_abbrev=False)
    p.add_argument("path", nargs="*")
    p.add_argument("--netuid", type=int)
    for name in ("--network", "--name", "--param", "--value", "--slot", "--by"):
        p.add_argument(name)
    p.add_argument("-n", dest="network")
    for s in SLOTS:
        p.add_argument("--" + s)
    p.add_argument("--gamma", action="append")
    p.add_argument("--no-gamma", action="store_true")
    a, _ = p.parse_known_args(words[1:])                # wallet, signer and output options are btcli's business
    path = [w.replace("_", "-") for w in a.path]
    group, verbs = path[0] if path else "", path[1:]
    if a.netuid is None:
        p.error("no --netuid")
    if group in ("hparams", "sudo", "su") and verbs[:1] == ["set"]:
        name = a.name or a.param
        if not name or a.value is None:
            p.error("--name and --value are needed")
        if name in ROOT_ONLY:
            raise ValueError("%s: only root can change it on chain, not the subnet's owner, and btcli refuses it%s" % (
                name, ". To see what it would do: --set kappa=0.6" if name == "kappa" else ""))
        if name == "activity_cutoff":
            raise ValueError("activity_cutoff is set as activity_cutoff_factor, in thousandths of an epoch (13889 is 5000 blocks at a tempo of 360)")
        if name not in NAMES:
            raise ValueError("%s is not a setting whose effect on pay is computed here. These are: %s" % (name, ", ".join(sorted(NAMES))))
        return Command(text, a.netuid, "hparams", NAMES[name][2], name, a.value, network=a.network)
    if group in ("subnets", "subnet", "s") and verbs[:1] == ["emission"] and verbs[1:2] and verbs[1] in ("set", "set-value", "increase", "decrease"):
        if a.gamma or a.no_gamma or (a.slot or "").startswith("gamma"):
            raise ValueError("shares for other subnets (gamma) are not computed here")
        kind = verbs[1]
        if kind == "set":
            given = {s: getattr(a, s) for s in SLOTS if getattr(a, s) is not None}
            if not {"owner", "validator", "miner"} <= set(given):
                p.error("--owner, --validator and --miner are needed")
            return Command(text, a.netuid, kind, EMISSION, parts={s: _share(v) for s, v in given.items()}, network=a.network)
        share = a.value if kind == "set-value" else a.by
        if a.slot not in SLOTS or share is None:
            p.error("--slot (%s) and %s are needed" % (", ".join(SLOTS), "--value" if kind == "set-value" else "--by"))
        return Command(text, a.netuid, kind, EMISSION, a.slot, share, {a.slot: _share(share)}, a.network)
    p.error("this one changes no pay or is not known")
    raise AssertionError


def limit_keys(netuid: int, limit: int) -> List[bytes]:
    return [prefix("LastRateLimitedBlock") + b"\x01" + u16(netuid) + struct.pack("<B", limit), prefix("AdminFreezeWindow"),
            prefix("OwnerHyperparamRateLimit"), prefix("SubnetEmissionWeightsRateLimit")]


def read_limits(raw: Sequence[Optional[bytes]]) -> Dict[str, int]:
    last, freeze, epochs, blocks = raw
    return {"last": dec_int(last, 8), "freeze": 10 if freeze is None else dec_int(freeze, 2),
            "epochs": 2 if epochs is None else dec_int(epochs, 2), "blocks": 360 if blocks is None else dec_int(blocks, 8)}


def limits(client: Client, netuid: int, limit: int, at: str) -> Dict[str, int]:
    """What decides whether an owner's change is accepted: the last one, the pause between two, and the freeze before an epoch."""
    return read_limits(client.query(limit_keys(netuid, limit), at))


def hidden_weights(client: Client, netuid: int, at: str) -> bool:
    """Are there commits of weights that wait to be revealed? As long as there are, the chain does not switch the consensus."""
    return any(client.call("state_getKeysPaged", ["0x" + netuid_key("TimelockedWeightCommits", netuid + k * MECHANISM_STRIDE).hex(), 1, None, at])
               for k in range(16))                          # the chain looks at all 16 possible mechanisms


def ask(client: Client, m: Metagraph, order: Command, at: str) -> Dict[str, Any]:
    """``acceptance`` for one btcli line, with what the chain says at block hash ``at``."""
    lim = limits(client, m.netuid, order.limit, at)
    switch = dict(order.settings(m)).get("consensus_mode")
    if switch and switch != m.params.consensus_mode:
        lim["hidden"] = hidden_weights(client, m.netuid, at)
    return acceptance(m, order.limit, lim)


def acceptance(m: Metagraph, limit: int, lim: Dict[str, int]) -> Dict[str, Any]:
    """Would the chain take the owner's change in the next block? If not, why, and from which block on (None: that cannot be said)."""
    tempo, nxt = m.params.tempo, m.block + 1
    pause = lim["blocks"] if limit == EMISSION else lim["epochs"] * tempo
    first, why = nxt, []
    if lim["last"] and nxt < lim["last"] + pause:
        first = lim["last"] + pause
        why.append("the owner changed this at block %d, and may again after %d blocks" % (lim["last"], pause))
    last = m.last_epoch or 0

    def frozen(block: int) -> bool:
        if m.pending_epoch and block < m.pending_epoch:
            return True
        due = max(last, m.pending_epoch or 0) + tempo       # an epoch the owner asked for has run by now, and the count starts from it
        while due <= block:                             # the epoch itself runs first in its block, then changes are taken again
            due += tempo
        return tempo > 0 and due - block < lim["freeze"]

    if frozen(first):
        why.append("the chain takes no owner's changes in the last %d blocks before an epoch" % lim["freeze"])
        while frozen(first):
            first += 1
    if lim.get("hidden"):
        why.append("the consensus cannot be switched while committed weights wait to be revealed. With commit-reveal on there are nearly always some")
        return {"now": False, "from_block": None, "blocks": None, "why": why}
    return {"now": first == nxt, "from_block": first, "blocks": first - m.block, "why": why}


def describe(got: Dict[str, Any]) -> str:
    if got["now"]:
        return "chain: no rate limit or freeze stands in the way now. The owner's key has to sign it; nothing was sent"
    if got["from_block"] is None:
        return "chain: refuses this now, and from when on it would not cannot be said: %s" % "; ".join(got["why"])
    return "chain: refuses this until block %d, in about %d minutes: %s" % (got["from_block"], max(1, round(got["blocks"] / 5)), "; ".join(got["why"]))


def command_for(m: Metagraph, name: str, value: Any) -> Optional[str]:
    """The btcli line that makes a change previewed with ``--set``. None if the owner cannot make it."""
    if name in ("emission_split", "miners_share"):
        parts = [math.floor(1e6 * x + 0.5) for x in value]      # btcli wants parts that add up exactly; halves go up, as on the page
        if name == "miners_share" or abs(sum(value) - 1) > 1e-6:
            return None
        parts[parts.index(max(parts))] += 1_000_000 - sum(parts)
        return "btcli subnets emission set --netuid %d %s" % (m.netuid, " ".join(
            "--%s %s%%" % (s, ("%d.%04d" % divmod(x, 10_000)).rstrip("0").rstrip(".")) for s, x in zip(SLOTS, parts) if x or s in SLOTS[2:]))
    theirs = next((k for k, v in NAMES.items() if v[0] == name), None)
    if theirs is None:
        return None
    if name == "activity_cutoff":
        value = -(-value * 1000 // m.params.tempo)
    text = {"yuma": "Yuma", "null": "Null"}.get(value, value) if name == "consensus_mode" else str(value).lower()
    return "btcli hparams set --netuid %d --name %s --value %s" % (m.netuid, theirs, text)
