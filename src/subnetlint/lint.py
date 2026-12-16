"""Run every check and assemble a report object."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from .config import Config
from .findings import Finding, sev_rank
from .metrics import concentration, miners, params, validators, weight_copy
from .model import Metagraph

DEDUCT = {"high": 12, "medium": 5, "low": 2, "info": 0}


@dataclass
class Report:
    metagraph: Metagraph
    findings: List[Finding]
    metrics: Dict[str, Any]
    score: int
    previous_block: Optional[int] = None

    @property
    def grade(self) -> str:
        s = self.score
        return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"

    def worst(self) -> str:
        return max((f.severity for f in self.findings), key=sev_rank, default="info")

    def count(self, sev: str) -> int:
        return sum(1 for f in self.findings if f.severity == sev)

    def has_at_least(self, sev: str) -> bool:
        return any(sev_rank(f.severity) >= sev_rank(sev) for f in self.findings)

    def to_dict(self) -> Dict[str, Any]:
        m = self.metagraph
        return {
            "tool": "subnetlint", "netuid": m.netuid, "network": m.network, "block": m.block,
            "neurons": m.n, "validators": int(m.validator_permit.sum()), "score": self.score,
            "grade": self.grade, "counts": {s: self.count(s) for s in ("high", "medium", "low", "info")},
            "metrics": {k: (round(v, 5) if isinstance(v, float) else v) for k, v in self.metrics.items()},
            "params": m.params.__dict__,
            "findings": [f.to_dict() for f in sorted(self.findings, key=lambda f: (-sev_rank(f.severity), f.code))],
        }


def lint(m: Metagraph, prev: Optional[Metagraph] = None, config: Optional[Config] = None) -> Report:
    cfg = config or Config()
    m.validate()
    findings: List[Finding] = []
    metrics: Dict[str, Any] = {"neurons": m.n, "validators": int(m.validator_permit.sum())}
    v = m.validators()
    if len(v) == 0 or m.weights[v].sum() == 0:
        findings.append(Finding("SL701", "high", "No permitted validator has set any weights.", [], {}))
    else:
        for mod in (concentration, validators):
            f, met = mod.check(m, cfg)
            findings += f
            metrics.update(met)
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
    score = max(0, 100 - sum(DEDUCT[x.severity] for x in findings))
    return Report(m, findings, metrics, int(score), prev.block if prev else None)
