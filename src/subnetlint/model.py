"""Plain data model for a subnet snapshot (a "metagraph")."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

SNAPSHOT_VERSION = 3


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


@dataclass
class Metagraph:
    """Dense, array-based view of one subnet at one block.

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
    params: Params = field(default_factory=Params)
    network: str = "unknown"
    source: str = "synthetic"

    @property
    def n(self) -> int:
        return len(self.hotkeys)

    def validators(self) -> np.ndarray:
        return np.flatnonzero(self.validator_permit)

    def miners(self) -> np.ndarray:
        """Uids that compete for incentive. The owner's own uids do not: the chain withholds what they are given."""
        mask = ~self.validator_permit
        if self.owner_uids:
            mask[self.owner_uids] = False
        return np.flatnonzero(mask)

    @property
    def null_consensus(self) -> bool:
        return self.params.consensus_mode == "null"

    def age(self) -> np.ndarray:
        """Blocks since registration."""
        return self.block - self.registered_at

    def validate(self) -> None:
        n = self.n
        for name in ("stake", "incentive", "dividends", "emission", "validator_trust",
                     "consensus", "validator_permit", "active", "last_update", "registered_at"):
            a = getattr(self, name)
            if a.shape != (n,):
                raise ValueError("%s has shape %s, expected (%d,)" % (name, a.shape, n))
        if self.weights.shape != (n, n):
            raise ValueError("weights has shape %s, expected (%d, %d)" % (self.weights.shape, n, n))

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
        if self.alpha_stake is not None:
            d["alpha_stake"] = self.alpha_stake.tolist()
        if self.root_stake is not None:
            d["root_stake"] = self.root_stake.tolist()
        for name in ("owner_uid", "owner_uids", "last_epoch"):
            if getattr(self, name) is not None:
                d[name] = getattr(self, name)
        if self.bonds is not None:
            d["bonds"] = {str(i): [[int(j), int(self.bonds[i, j])] for j in np.flatnonzero(self.bonds[i])]
                          for i in np.flatnonzero(self.bonds.any(axis=1))}
        for name in ("stake", "incentive", "dividends", "emission", "validator_trust",
                     "consensus", "last_update", "registered_at"):
            d[name] = getattr(self, name).tolist()
        d["validator_permit"] = self.validator_permit.astype(int).tolist()
        d["active"] = self.active.astype(int).tolist()
        sparse = {}
        for i in range(self.n):
            nz = np.flatnonzero(self.weights[i])
            if len(nz):
                sparse[str(i)] = [[int(j), float(round(self.weights[i, j], 8))] for j in nz]
        d["weights"] = sparse
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Metagraph":
        n = len(d["hotkeys"])
        w = np.zeros((n, n))
        for i, row in d["weights"].items():
            for j, v in row:
                w[int(i), int(j)] = v
        bonds = None
        if "bonds" in d:
            bonds = np.zeros((n, n))
            for i, row in d["bonds"].items():
                for j, v in row:
                    bonds[int(i), int(j)] = v
        f = lambda k: np.asarray(d[k], dtype=float)  # noqa: E731
        params = d.get("params", {})
        if d.get("version", 1) == 1 and d.get("source") == "chain":
            params = upgrade_v1_params(params)
        m = cls(
            netuid=int(d["netuid"]), block=int(d["block"]), hotkeys=list(d["hotkeys"]),
            stake=f("stake"), incentive=f("incentive"), dividends=f("dividends"),
            emission=f("emission"), validator_trust=f("validator_trust"),
            consensus=f("consensus"),
            validator_permit=np.asarray(d["validator_permit"], dtype=bool),
            active=np.asarray(d["active"], dtype=bool),
            last_update=np.asarray(d["last_update"], dtype=np.int64),
            registered_at=np.asarray(d["registered_at"], dtype=np.int64),
            weights=w, axons=list(d.get("axons") or [None] * n),
            alpha_stake=f("alpha_stake") if "alpha_stake" in d else None,
            root_stake=f("root_stake") if "root_stake" in d else None,
            tao_weight=float(d.get("tao_weight", 0.0)),
            bonds=bonds, owner_uid=d.get("owner_uid"), owner_uids=d.get("owner_uids"), last_epoch=d.get("last_epoch"),
            params=Params(**params), network=d.get("network", "unknown"),
            source=d.get("source", "snapshot"),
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
    with opener(path, "rb") as fh:  # type: ignore[operator]
        return Metagraph.from_dict(json.loads(fh.read().decode()))
