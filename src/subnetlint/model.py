"""Plain data model for a subnet snapshot (a "metagraph")."""
from __future__ import annotations

import gzip
import json
import zlib
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SNAPSHOT_VERSION = 4


@dataclass
class Params:
    """Subnet hyperparameters that matter for linting."""

    tempo: int = 360
    immunity_period: int = 5000
    activity_cutoff: int = 5000
    min_allowed_weights: int = 1
    max_weights_limit: int = 65535
    weights_rate_limit: int = 100
    commit_reveal: Optional[bool] = False      # None: unknown (see upgrade_v1_params)
    max_allowed_uids: int = 256
    burn: float = 0.0
    # Consensus settings, read since snapshot version 3. None: not recorded (older snapshot).
    consensus_mode: Optional[str] = None       # "yuma", or "null" (one validator's weights, dividends by stake)
    kappa: Optional[int] = None                # u16; share of stake that must back a weight
    yuma3: Optional[bool] = None
    bonds_penalty: Optional[int] = None        # u16
    bonds_moving_avg: Optional[int] = None     # per million
    liquid_alpha: Optional[bool] = None
    liquid_alpha_mode: Optional[str] = None    # which consensus liquid alpha uses: current, previous, auto
    alpha_low: Optional[int] = None            # u16
    alpha_high: Optional[int] = None           # u16
    alpha_steepness: Optional[int] = None
    stake_threshold: Optional[float] = None    # stake below this does not count
    mechanisms: Optional[int] = None
    weights_version: Optional[int] = None      # weights submitted with a lower version key are rejected; 0: any goes


def upgrade_v1_params(p: Dict[str, Any]) -> Dict[str, Any]:
    """Repair parameters of version 1 snapshots read from a chain.

    subnetlint 0.1.0 stored False/0 when a subnet had never set a parameter, but the runtime then uses its own default
    (commit-reveal on, rate limit 100, max weight 65535). "Never set" and "set to off" cannot be told apart afterwards,
    so commit_reveal becomes None (unknown). ``archive build --recheck-params`` recovers the true value.
    """
    p = dict(p)
    if not p.get("commit_reveal"):
        p["commit_reveal"] = None
    if not p.get("weights_rate_limit"):
        p["weights_rate_limit"] = 100
    if not p.get("max_weights_limit"):
        p["max_weights_limit"] = 65535
    return p


def printable(text: str, limit: int = 200) -> str:
    """Text from a chain or a file, without line breaks and control characters that could change what a terminal shows."""
    return "".join(ch for ch in " ".join(str(text).split()) if ch.isprintable())[:limit]


def _round8(x: float) -> float:
    return float(round(x, 8))


def _sparse(a: np.ndarray, kind: Any) -> Dict[str, List[List[Any]]]:
    return {str(i): [[int(j), kind(a[i, j])] for j in np.flatnonzero(a[i])] for i in np.flatnonzero(a.any(axis=1))}


def _dense(rows: Dict[str, List[List[Any]]], n: int) -> np.ndarray:
    a = np.zeros((n, n))
    for i, row in rows.items():
        for j, v in row:
            a[int(i), int(j)] = v
    return a


@dataclass
class Mechanism:
    """What one incentive mechanism has of its own. Stake, permits, settings and registrations are the subnet's."""

    weights: np.ndarray
    last_update: np.ndarray
    incentive: np.ndarray
    consensus: np.ndarray
    bonds: Optional[np.ndarray] = None


@dataclass
class Metagraph:
    """Dense, array-based view of one subnet at one block.

    A subnet can run several incentive mechanisms and split its emission over them. ``weights``, ``last_update``,
    ``incentive`` and ``bonds`` here are those of mechanism 0. If there are more, ``mechanisms`` lists all of them,
    ``mechanism_split`` says how much of the emission each one hands out, ``mechanism(k)`` is the subnet as mechanism
    ``k`` sees it, and ``earned()`` is the incentive over all of them.

    ``stake`` is the *effective* consensus stake: ``alpha + tao_weight * root``, where both parts are what remains after
    child-key delegation (see ``chain.inherit``). ``alpha_stake`` and ``root_stake`` are the hotkey's own holdings.

    All per-neuron arrays have length ``n`` and are indexed by uid.
    ``weights[i, j]`` is the weight validator ``i`` assigns to uid ``j`` in
    [0, 1] (rows are normalised to sum to 1, or all-zero if unset).
    """

    netuid: int
    block: int
    hotkeys: List[str]
    stake: np.ndarray
    incentive: np.ndarray
    dividends: np.ndarray
    emission: np.ndarray
    validator_trust: np.ndarray
    consensus: np.ndarray
    validator_permit: np.ndarray
    active: np.ndarray
    last_update: np.ndarray
    registered_at: np.ndarray
    weights: np.ndarray
    axons: List[Optional[str]] = field(default_factory=list)
    alpha_stake: Optional[np.ndarray] = None   # subnet alpha held by the hotkey
    root_stake: Optional[np.ndarray] = None    # root-network TAO held by the hotkey (validators only)
    tao_weight: float = 0.0                    # share of root stake that counts towards consensus weight
    bonds: Optional[np.ndarray] = None         # raw u16 bond values as stored on chain, needed to compute the next epoch
    owner_uid: Optional[int] = None            # uid of the subnet owner's hotkey
    owner_uids: Optional[List[int]] = None     # uids whose miner incentive the chain burns or recycles (None: unknown)
    last_epoch: Optional[int] = None           # block of the last epoch
    pending_epoch: Optional[int] = None        # block of an epoch scheduled outside the usual rhythm
    mechanisms: List[Mechanism] = field(default_factory=list)      # every mechanism if there is more than one, else empty
    mechanism_split: List[float] = field(default_factory=list)     # share of emission per mechanism, sums to 1
    params: Params = field(default_factory=Params)
    network: str = "unknown"
    source: str = "synthetic"
    name: str = ""                             # what the subnet calls itself on chain
    # How the subnet's new alpha is split: burned, recycled, owner, validators (root included), miners. The owner decides.
    emission_split: Optional[List[float]] = None
    alpha_per_block: Optional[float] = None    # the new alpha that is split, per block

    @property
    def n(self) -> int:
        return len(self.hotkeys)

    def mechanism(self, k: int) -> "Metagraph":
        """The subnet as if mechanism ``k`` were its only one."""
        if not self.mechanisms:
            if k:
                raise IndexError("subnet %d has one mechanism" % self.netuid)
            return self
        x = self.mechanisms[k]
        return replace(self, weights=x.weights, last_update=x.last_update, incentive=x.incentive, consensus=x.consensus,
                       bonds=x.bonds, mechanisms=[], mechanism_split=[], params=replace(self.params, mechanisms=1))

    def earned(self) -> np.ndarray:
        """Share of the subnet's miner incentive per uid, over all mechanisms."""
        if not self.mechanisms:
            return self.incentive
        return np.sum([s * x.incentive for s, x in zip(self.mechanism_split, self.mechanisms)], axis=0)

    def never_voted(self) -> np.ndarray:
        """Uids that have not set or committed weights in any mechanism since they registered.

        Registration writes the current block into both fields, so they are equal until the first weights.
        """
        out = np.ones(self.n, dtype=bool)
        for x in self.mechanisms or [self]:
            out &= (x.last_update <= self.registered_at) & ~x.weights.any(axis=1)
        return out

    def validators(self) -> np.ndarray:
        """Uids with a validator permit. A miner with enough stake gets one too, see ``miners``."""
        return np.flatnonzero(self.validator_permit)

    def miners(self) -> np.ndarray:
        """Uids that compete for incentive. The owner's own uids do not: the chain withholds what they are given.

        The chain hands permits to the uids with the most stake, whatever they do, so a permit alone does not make a
        validator. A uid with a permit that earns incentive and has never set weights is counted as a miner.
        """
        mask = ~self.validator_permit
        if self.owner_uids is not None:        # snapshots before 0.3.0 are judged as they were then
            mask |= (self.earned() > 0) & self.never_voted()
        if self.owner_uids:
            mask[self.owner_uids] = False
        return np.flatnonzero(mask)

    def raters(self) -> np.ndarray:
        """Permit holders to judge as validators: without the miners among them, and without idle uids of the owner."""
        mask = self.validator_permit.copy()
        if self.owner_uids is not None:
            mask[self.miners()] = False
            mask[np.asarray(self.owner_uids, dtype=int)] &= ~self.never_voted()[np.asarray(self.owner_uids, dtype=int)]
        return np.flatnonzero(mask)

    def paying(self) -> List[int]:
        """Mechanisms that get a share of the emission."""
        return [k for k, s in enumerate(self.mechanism_split) if s > 0] or [0]

    @property
    def null_consensus(self) -> bool:
        return self.params.consensus_mode == "null"

    @property
    def emission_elsewhere(self) -> float:
        """The part of the emission that the owner gives to other subnets' gamma. The five parts of the split leave it out."""
        return 0.0 if self.emission_split is None else max(0.0, 1.0 - sum(self.emission_split))

    def alpha_per_day(self) -> Tuple[float, float]:
        """What the subnet sets aside a day, in its own token, for all its miners and for all its validators.

        The owner decides the split, see ``emission_split``. A block takes 12 seconds, so a day has 7200. Miner incentive on the
        owner's hotkeys is part of the first number, although it is burned or recycled. The second is split further among
        child keys, root and subnet stake and the validators' take, so a validator's dividend share times this is not what
        its hotkey receives. Zero if unknown: synthetic subnets, and snapshots that did not record it.
        """
        if self.emission_split is None or self.alpha_per_block is None:
            return 0.0, 0.0
        return self.emission_split[4] * self.alpha_per_block * 7200, self.emission_split[3] * self.alpha_per_block * 7200

    def age(self) -> np.ndarray:
        """Blocks since registration."""
        return self.block - self.registered_at

    def validate(self) -> None:
        n, p = self.n, self.params
        needed = ["tempo", "immunity_period", "activity_cutoff", "min_allowed_weights", "weights_rate_limit"]
        if p.consensus_mode is not None:
            needed += ["kappa", "bonds_penalty", "bonds_moving_avg", "alpha_low", "alpha_high", "alpha_steepness"]
        for name in needed:
            if isinstance(getattr(p, name), bool) or not isinstance(getattr(p, name), (int, float)):
                raise ValueError("parameter %s is %r, not a number" % (name, getattr(p, name)))
        if not n:
            raise ValueError("no neurons")
        for name in ("block", "last_epoch", "pending_epoch"):
            if not isinstance(getattr(self, name), int) and (name == "block" or getattr(self, name) is not None):
                raise ValueError("%s is %r, not a block number" % (name, getattr(self, name)))
        for name in ("stake", "incentive", "dividends", "emission", "validator_trust",
                     "consensus", "validator_permit", "active", "last_update", "registered_at"):
            a = getattr(self, name)
            if a.shape != (n,):
                raise ValueError("%s has shape %s, expected (%d,)" % (name, a.shape, n))
            if not np.isfinite(a).all():
                raise ValueError("%s has values that are not numbers" % name)
        if self.weights.shape != (n, n):
            raise ValueError("weights has shape %s, expected (%d, %d)" % (self.weights.shape, n, n))
        if len(self.mechanisms) != len(self.mechanism_split) or len(self.mechanisms) == 1:
            raise ValueError("mechanisms and mechanism_split must list every mechanism, or be empty if there is one")
        if len(self.hotkeys) != n or len(self.axons) != n:
            raise ValueError("%d hotkeys and %d axons for %d uids" % (len(self.hotkeys), len(self.axons), n))
        for u in [*(self.owner_uids or []), *([] if self.owner_uid is None else [self.owner_uid])]:
            if not isinstance(u, int) or not 0 <= u < n:
                raise ValueError("owner uid %r does not exist" % (u,))
        if self.emission_split is not None and not (len(self.emission_split) == 5 and all(
                isinstance(x, (int, float)) and 0 <= x <= 1 for x in self.emission_split)):
            raise ValueError("emission_split has to be five numbers from 0 to 1")
        for x in self.mechanisms:
            if x.weights.shape != (n, n) or not all(a.shape == (n,) for a in (x.last_update, x.incentive, x.consensus)):
                raise ValueError("a mechanism does not have %d uids" % n)

    # ---- (de)serialisation -------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "version": SNAPSHOT_VERSION,
            "netuid": self.netuid,
            "block": self.block,
            "network": self.network,
            "source": self.source,
            "hotkeys": self.hotkeys,
            "axons": self.axons,
            "params": self.params.__dict__,
            "tao_weight": self.tao_weight,
        }
        if self.name:
            d["name"] = self.name
        if self.alpha_stake is not None:
            d["alpha_stake"] = self.alpha_stake.tolist()
        if self.root_stake is not None:
            d["root_stake"] = self.root_stake.tolist()
        for name in ("owner_uid", "owner_uids", "last_epoch", "pending_epoch", "emission_split", "alpha_per_block"):
            if getattr(self, name) is not None:
                d[name] = getattr(self, name)
        if self.bonds is not None:
            d["bonds"] = _sparse(self.bonds, int)
        for name in ("stake", "incentive", "dividends", "emission", "validator_trust",
                     "consensus", "last_update", "registered_at"):
            d[name] = getattr(self, name).tolist()
        d["validator_permit"] = self.validator_permit.astype(int).tolist()
        d["active"] = self.active.astype(int).tolist()
        d["weights"] = _sparse(self.weights, _round8)
        if self.mechanisms:
            # Mechanism 0 is already above, except for its own consensus.
            d["mechanism_split"] = self.mechanism_split
            d["mechanisms"] = [{"consensus": self.mechanisms[0].consensus.tolist()}] + [
                dict({"weights": _sparse(x.weights, _round8), "last_update": x.last_update.tolist(),
                      "incentive": x.incentive.tolist(), "consensus": x.consensus.tolist()},
                     **({} if x.bonds is None else {"bonds": _sparse(x.bonds, int)})) for x in self.mechanisms[1:]]
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Metagraph":
        n = len(d["hotkeys"])
        split = d.get("emission_split")
        if split is not None and len(split) != 5:
            raise ValueError("emission_split must have 5 parts")
        w = _dense(d["weights"], n)
        bonds = _dense(d["bonds"], n) if "bonds" in d else None
        f = lambda k: np.asarray(d[k], dtype=float)  # noqa: E731
        last_update = np.asarray(d["last_update"], dtype=np.int64)
        mechs = [Mechanism(_dense(x["weights"], n), np.asarray(x["last_update"], dtype=np.int64),
                           np.asarray(x["incentive"], dtype=float), np.asarray(x["consensus"], dtype=float),
                           _dense(x["bonds"], n) if "bonds" in x else None) for x in d.get("mechanisms", [])[1:]]
        if mechs:
            mechs.insert(0, Mechanism(w, last_update, f("incentive"), np.asarray(d["mechanisms"][0]["consensus"], dtype=float), bonds))
        params = d.get("params", {})
        if d.get("version", 1) == 1 and d.get("source") == "chain":
            params = upgrade_v1_params(params)
        m = cls(
            netuid=int(d["netuid"]), block=int(d["block"]), hotkeys=[printable(h) for h in d["hotkeys"]],
            stake=f("stake"), incentive=f("incentive"), dividends=f("dividends"),
            emission=f("emission"), validator_trust=f("validator_trust"),
            consensus=f("consensus"),
            validator_permit=np.asarray(d["validator_permit"], dtype=bool),
            active=np.asarray(d["active"], dtype=bool),
            last_update=last_update,
            registered_at=np.asarray(d["registered_at"], dtype=np.int64),
            weights=w, axons=[a and printable(a) for a in d.get("axons") or [None] * n],
            alpha_stake=f("alpha_stake") if "alpha_stake" in d else None,
            root_stake=f("root_stake") if "root_stake" in d else None,
            tao_weight=float(d.get("tao_weight", 0.0)),
            bonds=bonds, owner_uid=d.get("owner_uid"), owner_uids=d.get("owner_uids"), last_epoch=d.get("last_epoch"),
            pending_epoch=d.get("pending_epoch"), mechanisms=mechs, mechanism_split=list(d.get("mechanism_split", [])),
            params=Params(**params), network=printable(d.get("network", "unknown")),
            source=d.get("source", "snapshot"), name=printable(d.get("name", ""), 40),
            emission_split=split, alpha_per_block=d.get("alpha_per_block"),
        )
        m.validate()
        return m


def save_snapshot(m: Metagraph, path: str) -> None:
    raw = json.dumps(m.to_dict(), separators=(",", ":")).encode()
    if path.endswith(".gz"):
        with gzip.open(path, "wb") as fh:
            fh.write(raw)
    else:
        with open(path, "wb") as fh:
            fh.write(raw)


def load_snapshot(path: str) -> Metagraph:
    opener = gzip.open if path.endswith(".gz") else open
    with open(path, "rb"):
        pass                    # a missing or unreadable file is reported as such, everything below as a bad snapshot
    try:
        with opener(path, "rb") as fh:  # type: ignore[operator]
            m = Metagraph.from_dict(json.loads(fh.read().decode()))
        m.validate()
        return m
    except (OSError, EOFError, zlib.error, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as ex:
        raise ValueError("%s is not a complete subnetlint snapshot (%s: %s)" % (path, type(ex).__name__, str(ex)[:120])) from ex
