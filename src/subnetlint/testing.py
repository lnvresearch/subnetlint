"""Helpers for asserting subnet health inside your own test-suite."""
from __future__ import annotations

from .findings import sev_rank
from .lint import Report


def assert_healthy(report: Report, max_severity: str = "low", ignore=()) -> None:
    """Fail if the report contains a finding above ``max_severity`` (codes in ``ignore`` are skipped)."""
    bad = [f for f in report.findings
           if sev_rank(f.severity) > sev_rank(max_severity) and f.code not in set(ignore)]
    if bad:
        raise AssertionError("subnetlint findings above '%s':\n%s" % (
            max_severity, "\n".join("  %s [%s] %s" % (f.code, f.severity, f.message) for f in bad)))
