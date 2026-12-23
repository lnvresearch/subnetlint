"""Run every check and assemble a report object."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Optional

import numpy as np

from .config import Config
from .findings import Finding, sev_rank
from .metrics import concentration, miners, params, validators, weight_copy
from .model import Metagraph

# Rules about particular validators: if none of them is the same, it is a different finding.
PER_GROUP = {"SL101", "SL103", "SL105", "SL301", "SL302"}
# Rules about what single validators do: one more of them, with 1% or more of the validator stake, is worse than the baseline.
PER_VALIDATOR = {"SL201", "SL202", "SL203", "SL204", "SL206", "SL601"}
# The number in a finding's data that says how bad it is, 0 to 1. Up by WORSE_BY or more, a finding is worse than its baseline.
EXTENT = {"SL101": "top1_share", "SL102": "top1_share", "SL103": "top1_share", "SL104": "share", "SL106": "missing", "SL201": "stake_share",
          "SL202": "stake_share", "SL203": "stake_share", "SL206": "stake_share", "SL301": "stake_share", "SL401": "share",
          "SL402": "share", "SL404": "incentive_share"}
WORSE_BY = 0.1
DEDUCT = {"high": 12, "medium": 5, "low": 2, "info": 0}


@dataclass
class Report:
    metagraph: Metagraph
    findings: List[Finding]
    metrics: Dict[str, Any]
    score: int
    previous_block: Optional[int] = None
    baseline: Optional[List[Dict[str, Any]]] = None     # findings accepted earlier, see new_findings()
    ignored: FrozenSet[str] = frozenset()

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
        """Findings that are not in the baseline, or are worse than there. All of them without a baseline.

        Worse means a higher severity, a share (``EXTENT``) that is 10 percentage points or more above the accepted one, or
        another validator behind it.
        """
        return [f for f in self.findings if self.baseline is None or not self._known(f)]

    def _known(self, f: Finding) -> bool:
        m = self.metagraph
        keys = {m.hotkeys[u] for u in f.uids}
        stake = dict(zip(m.hotkeys, m.stake / max(float(m.stake[m.raters()].sum()), 1e-30)))
        extent = f.data.get(EXTENT.get(f.code, ""))

        def grown(b: Dict[str, Any]) -> bool:
            old = (b.get("data") or {}).get(EXTENT.get(f.code, ""))
            return extent is not None and isinstance(old, (int, float)) and extent >= old + WORSE_BY - 1e-9

        return any(b["code"] == f.code and sev_rank(b["severity"]) >= sev_rank(f.severity) and not grown(b)
                   and (b.get("data") or {}).get("mechanism") == f.data.get("mechanism")
                   and (f.code not in PER_GROUP or keys & set(b.get("hotkeys", [])))
                   and (f.code not in PER_VALIDATOR or all(stake[k] < 0.01 for k in keys - set(b.get("hotkeys", []))))
                   for b in self.baseline or [])

    def resolved(self) -> List[str]:
        """Rule codes in the baseline that no longer fire."""
        return sorted({b["code"] for b in self.baseline or []} - {f.code for f in self.findings} - self.ignored)


def load_baseline(path: str, netuid: Optional[int] = None) -> List[Dict[str, Any]]:
    """Findings of an earlier ``subnetlint scan --format json`` report, of subnet ``netuid`` if given."""
    try:
        with open(path, encoding="utf-8") as fh:
            report = json.load(fh)
        found = report["findings"]
        for b in found:
            b["code"], sev_rank(b["severity"])
    except (OSError, ValueError, KeyError, TypeError) as ex:
        raise ValueError("%s is not a subnetlint JSON report (%s: %s)" % (path, type(ex).__name__, ex))
    if netuid is not None and report.get("netuid", netuid) != netuid:
        raise ValueError("%s is a report of subnet %s, not of subnet %d" % (path, report["netuid"], netuid))
    return found


def lint(m: Metagraph, prev: Optional[Metagraph] = None, config: Optional[Config] = None,
         baseline: Optional[List[Dict[str, Any]]] = None, ignore: Iterable[str] = ()) -> Report:
    cfg, ignore = config or Config(), set(ignore)
    m.validate()
    findings: List[Finding] = []
    metrics: Dict[str, Any] = {"neurons": m.n, "validators": int(m.validator_permit.sum())}

    def add(result, mechanism: Optional[int] = None) -> None:
        f, met = result
        for x in f if mechanism is not None else ():
            x.message, x.data = "Mechanism %d: %s" % (mechanism, x.message), dict(x.data, mechanism=mechanism)
        findings.extend(f)
        for key, val in met.items():
            if mechanism is not None:               # the plain name keeps its meaning: the worst of all mechanisms
                metrics["mechanism_%d_%s" % (mechanism, key)] = val
                val = max(val, metrics.get(key, val))
            metrics[key] = val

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
    findings = [x for x in findings if x.code not in ignore]
    # The same problem in two mechanisms is one problem.
    lost: Dict[str, Dict[Optional[int], int]] = {}
    for x in findings:
        per = lost.setdefault(x.code, {})
        per[x.data.get("mechanism")] = per.get(x.data.get("mechanism"), 0) + DEDUCT[x.severity]
    score = max(0, 100 - sum(max(per.values()) for per in lost.values()))
    return Report(m, findings, metrics, int(score), prev.block if prev else None, baseline, frozenset(ignore))
