"""Run every check and assemble a report object."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

from .config import Config
from .findings import Finding, sev_rank
from .metrics import concentration, miners, params, validators, weight_copy
from .model import Metagraph

# Rules that report each group of validators separately: a different group is a different finding.
PER_GROUP = {"SL301", "SL302"}
DEDUCT = {"high": 12, "medium": 5, "low": 2, "info": 0}


@dataclass
class Report:
    metagraph: Metagraph
    findings: List[Finding]
    metrics: Dict[str, Any]
    score: int
    previous_block: Optional[int] = None
    baseline: Optional[List[Dict[str, Any]]] = None     # findings accepted earlier, see new_findings()

    @property
    def grade(self) -> str:
        s = self.score
        return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"

    def worst(self) -> str:
        return max((f.severity for f in self.findings), key=sev_rank, default="info")

    def count(self, sev: str) -> int:
        return sum(1 for f in self.findings if f.severity == sev)

    def has_at_least(self, sev: str) -> bool:
        """True if a finding of this severity or worse exists that the baseline does not already accept."""
        return any(sev_rank(f.severity) >= sev_rank(sev) for f in self.new_findings())

    def to_dict(self) -> Dict[str, Any]:
        m = self.metagraph
        return {
            "tool": "subnetlint", "netuid": m.netuid, "network": m.network, "block": m.block,
            "neurons": m.n, "validators": int(m.validator_permit.sum()), "score": self.score,
            "grade": self.grade, "counts": {s: self.count(s) for s in ("high", "medium", "low", "info")},
            "metrics": {k: (round(v, 5) if isinstance(v, float) else v) for k, v in self.metrics.items()},
            "params": m.params.__dict__,
            "findings": [dict(f.to_dict(), hotkeys=[m.hotkeys[u] for u in f.uids],
                              **({} if self.baseline is None else {"new": f in self.new_findings()}))
                         for f in sorted(self.findings, key=lambda f: (-sev_rank(f.severity), f.code))],
        }

    def new_findings(self) -> List[Finding]:
        """Findings that are not in the baseline, or are more severe than there. All of them without a baseline."""
        return [f for f in self.findings if self.baseline is None or not self._known(f)]

    def _known(self, f: Finding) -> bool:
        keys = {self.metagraph.hotkeys[u] for u in f.uids}
        return any(b["code"] == f.code and sev_rank(b["severity"]) >= sev_rank(f.severity)
                   and (f.code not in PER_GROUP or keys & set(b.get("hotkeys", [])))
                   for b in self.baseline or [])

    def resolved(self) -> List[str]:
        """Rule codes in the baseline that no longer fire."""
        return sorted({b["code"] for b in self.baseline or []} - {f.code for f in self.findings})


def load_baseline(path: str) -> List[Dict[str, Any]]:
    """Findings of an earlier ``subnetlint scan --format json`` report."""
    try:
        with open(path) as fh:
            found = json.load(fh)["findings"]
        for b in found:
            b["code"], sev_rank(b["severity"])
        return found
    except (OSError, ValueError, KeyError, TypeError) as ex:
        raise ValueError("%s is not a subnetlint JSON report (%s: %s)" % (path, type(ex).__name__, ex))


def lint(m: Metagraph, prev: Optional[Metagraph] = None, config: Optional[Config] = None,
         baseline: Optional[List[Dict[str, Any]]] = None, ignore: Iterable[str] = ()) -> Report:
    cfg = config or Config()
    m.validate()
    findings: List[Finding] = []
    metrics: Dict[str, Any] = {"neurons": m.n, "validators": int(m.validator_permit.sum())}
    v = m.validators()
    if (m.params.mechanisms or 1) > 1:
        findings.append(Finding("SL702", "info", "The subnet has %d mechanisms; incentive and weight checks cover the first."
                                % m.params.mechanisms, [], {}))
    if not m.null_consensus and (len(v) == 0 or m.weights[v].sum() == 0):
        findings.append(Finding("SL701", "high", "No permitted validator has set any weights.", [], {}))
    else:
        for mod in (concentration, validators):
            f, met = mod.check(m, cfg)
            findings += f
            metrics.update(met)
        if not m.null_consensus:       # copying pays nothing when only one validator counts
            f, met = weight_copy.check(m, cfg, prev)
            findings += f
            metrics.update(met)
    f, met = miners.check(m, cfg)
    findings += f
    metrics.update(met)
    copy = any(x.code in ("SL301", "SL302") for x in findings)
    f, met = params.check(m, cfg, copy)
    findings += f
    metrics.update(met)
    findings = [x for x in findings if x.code not in set(ignore)]
    score = max(0, 100 - sum(DEDUCT[x.severity] for x in findings))
    return Report(m, findings, metrics, int(score), prev.block if prev else None, baseline)
