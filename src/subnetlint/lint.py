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
            "tool": "subnetlint", "netuid": m.netuid, "name": m.name, "network": m.network, "block": m.block,
            "neurons": m.n, "validators": int(m.validator_permit.sum()), "score": self.score,
            "grade": self.grade, "counts": {s: self.count(s) for s in ("high", "medium", "low", "info")},
            "metrics": {k: (round(v, 5) if isinstance(v, float) else v) for k, v in self.metrics.items()},
            "params": m.params.__dict__,
            **({"mechanism_split": [round(s, 6) for s in m.mechanism_split]} if m.mechanisms else {}),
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
                   and (b.get("data") or {}).get("mechanism") == f.data.get("mechanism")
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

    def add(result, mechanism: Optional[int] = None) -> None:
        f, met = result
        for x in f if mechanism is not None else ():
            x.message, x.data = "Mechanism %d: %s" % (mechanism, x.message), dict(x.data, mechanism=mechanism)
        findings.extend(f)
        for key, val in met.items():
            metrics[key if mechanism is None else "mechanism_%d_%s" % (mechanism, key)] = val

    if m.mechanisms:
        findings.append(Finding("SL702", "info", "The subnet runs %d mechanisms and splits its emission over them: %s."
                                % (len(m.mechanisms), ", ".join("%d gets %.4g%%" % (k, 100 * s) for k, s in enumerate(m.mechanism_split))),
                                [], {"split": [round(s, 4) for s in m.mechanism_split]}))
    elif (m.params.mechanisms or 1) > 1:           # a 0.3.0 snapshot, which has the data of the first only
        findings.append(Finding("SL702", "info", "The subnet has %d mechanisms; incentive and weight checks cover the first."
                                % m.params.mechanisms, [], {}))
    v, null = m.validators(), m.null_consensus
    paying = [(k if m.mechanisms else None, m.mechanism(k)) for k in m.paying()]
    if not null and (len(v) == 0 or not any(x.weights[v].any() for _, x in paying)):
        findings.append(Finding("SL701", "high", "No permitted validator has set any weights.", [], {}))
    else:
        add(concentration.check(m, cfg))
        for k, x in paying:
            add(validators.check(x, cfg), k)
        add(validators.check_results(m, cfg))
        for k, x in paying if not null else ():        # copying pays nothing when only one validator counts
            old = prev if prev is None or k is None else prev.mechanism(k) if k < len(prev.mechanisms) else None
            add(weight_copy.check(x, cfg, old), k)
    add(miners.check(m, cfg))
    copy = any(x.code in ("SL301", "SL302") for x in findings)
    add(params.check(m, cfg, copy))
    findings = [x for x in findings if x.code not in set(ignore)]
    # The same problem in two mechanisms is one problem.
    lost: Dict[str, Dict[Optional[int], int]] = {}
    for x in findings:
        per = lost.setdefault(x.code, {})
        per[x.data.get("mechanism")] = per.get(x.data.get("mechanism"), 0) + DEDUCT[x.severity]
    score = max(0, 100 - sum(max(per.values()) for per in lost.values()))
    return Report(m, findings, metrics, int(score), prev.block if prev else None, baseline)
