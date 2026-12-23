from __future__ import annotations

import shutil
import textwrap

import numpy as np

from .. import __version__
from ..findings import sev_rank
from ..metrics.stats import share

COL = {"high": "\033[1;31m", "medium": "\033[33m", "low": "\033[36m", "info": "\033[2m"}
RST, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"


def validator_rows(m, limit=12):
    v = m.raters()
    ss, ds = share(m.stake[v]), share(m.dividends[v])
    views = [m.mechanism(k) for k in m.paying()]
    rows = []
    for k in np.argsort(-m.stake[v])[:limit]:
        u = int(v[k])
        rows.append({"uid": u, "hotkey": m.hotkeys[u], "stake_share": float(ss[k]), "vtrust": float(m.validator_trust[u]),
                     "dividend_share": float(ds[k]), "age": int(m.block - max(x.last_update[u] for x in views)),
                     "nnz": int(sum((x.weights[u] > 0).sum() for x in views))})
    return rows


def miner_rows(m, limit=5):
    mi, earned = m.miners(), m.earned()
    return [{"uid": int(mi[k]), "hotkey": m.hotkeys[mi[k]], "incentive": float(earned[mi[k]])}
            for k in np.argsort(-earned[mi], kind="stable")[:limit]]


def _t(rows, cols):
    w = [max(len(c[0]), *(len(c[1](r)) for r in rows)) if rows else len(c[0]) for c in cols]
    head = "  ".join(c[0].ljust(w[i]) for i, c in enumerate(cols))
    body = ["  ".join(c[1](r).ljust(w[i]) for i, c in enumerate(cols)).rstrip() for r in rows]
    return [head] + body


def line_width() -> int:
    return max(60, min(shutil.get_terminal_size((110, 24)).columns, 140))


def render_text(rep, color: bool = False, verbose: bool = False, width: int = 0) -> str:
    width = max(width or line_width(), 40)
    m = rep.metagraph
    c = (lambda s, k: COL[k] + s + RST) if color else (lambda s, k: s)
    b = (lambda s: BOLD + s + RST) if color else (lambda s: s)
    L = []
    head = "subnetlint %s" % __version__
    info = "subnet %d%s (%s)  block %d  %d neurons, %d validators" % (m.netuid, m.name and " " + m.name, m.network, m.block, m.n, int(m.validator_permit.sum()))
    if len(head) + 2 + len(info) <= width:
        L.append(b(head) + "  " + info)
    else:
        L += [b(head), info]
    L.append("health score %s/100  grade %s   high %d  medium %d  low %d  info %d"
             % (b(str(rep.score)), b(rep.grade), rep.count("high"), rep.count("medium"), rep.count("low"), rep.count("info")))
    L.append("")
    fresh = rep.new_findings()
    L.append(b("FINDINGS") + (" (none)" if not rep.findings else ""))
    if rep.baseline is not None:
        gone = rep.resolved()
        L.append("  %d new or worse than the baseline (marked +), %d already known%s"
                 % (len(fresh), len(rep.findings) - len(fresh), ", resolved: " + " ".join(gone) if gone else ""))
    for f in sorted(rep.findings, key=lambda f: (-sev_rank(f.severity), f.code)):
        parts = textwrap.wrap(f.message, width - 18) or [""]
        L.append("  %s %s  %s" % (c("[%-6s]" % f.severity.upper(), f.severity), f.code, parts[0]))
        if rep.baseline is not None and any(f is x for x in fresh):
            L[-1] = b("+") + L[-1][1:]
        L += [" " * 18 + x for x in parts[1:]]
        if f.uids:
            u = ", ".join(str(x) for x in f.uids[:12]) + (" ..." if len(f.uids) > 12 else "")
            L.append("             uids: %s" % u)
        if verbose:
            from ..findings import RULES
            L += ["             fix: " + x if i == 0 else "                  " + x
                  for i, x in enumerate(textwrap.wrap(RULES[f.code].fix, width - 22))]
    L.append("")
    L.append(b("VALIDATORS") + " (top by stake)")
    cols = [("uid", lambda r: str(r["uid"])), ("hotkey", lambda r: r["hotkey"][:10] + ".."),
            ("stake%", lambda r: "%.1f" % (100 * r["stake_share"])), ("vtrust", lambda r: "%.3f" % r["vtrust"]),
            ("div%", lambda r: "%.1f" % (100 * r["dividend_share"])), ("idle_blocks", lambda r: str(r["age"])),
            ("weights", lambda r: str(r["nnz"]))]
    L += ["  " + x for x in _t(validator_rows(m), cols)]
    L.append("")
    L.append(b("TOP MINERS") + " by incentive")
    L += ["  " + x for x in _t(miner_rows(m), [("uid", lambda r: str(r["uid"])), ("hotkey", lambda r: r["hotkey"][:10] + ".."),
                                              ("incentive%", lambda r: "%.2f" % (100 * r["incentive"]))])]
    L.append("")
    p = m.params
    L.append(b("PARAMETERS"))
    L += textwrap.wrap("tempo %d, immunity %d, activity_cutoff %d, rate_limit %d, min_weights %d, commit_reveal %s"
                       % (p.tempo, p.immunity_period, p.activity_cutoff, p.weights_rate_limit, p.min_allowed_weights,
                          {True: "on", False: "off"}.get(p.commit_reveal, "unknown"))
                       + (", consensus %s%s" % ("Yuma3" if p.yuma3 and not m.null_consensus else p.consensus_mode.capitalize(),
                                                ", liquid alpha" if p.liquid_alpha else "") if p.consensus_mode else ""), width - 2, initial_indent="  ", subsequent_indent="  ")
    if m.emission_split is not None:
        burn, recycle, owner, vals, miners = (100 * x for x in m.emission_split)
        L += textwrap.wrap("emission: %.0f%% for miners, %.0f%% for validators, %.0f%% for the owner, %.0f%% burned or recycled%s%s"
                           % (miners, vals, owner, burn + recycle,
                              ", %.0f%% for service credits (gamma) of other subnets" % (100 * m.emission_elsewhere) if m.emission_elsewhere >= 0.005 else "", "; {:,.0f} alpha a day in all".format(7200 * m.alpha_per_block) if m.alpha_per_block else ""),
                           width - 2, initial_indent="  ", subsequent_indent="  ")
    return "\n".join(L) + "\n"
