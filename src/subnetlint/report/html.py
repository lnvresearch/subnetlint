"""Self-contained HTML report: inline CSS and SVG, no scripts, no external requests."""
from __future__ import annotations

import html
from typing import List

import numpy as np

from .. import __version__
from ..findings import RULES, sev_rank
from ..metrics.stats import cosine_matrix, share
from .text import miner_rows, validator_rows

CSS = """
:root{--bg:#f6f7f9;--fg:#15181d;--mut:#5b6573;--card:#fff;--line:#dde1e7;--acc:#2457d6;
--high:#c62828;--medium:#b26a00;--low:#0a7c8c;--info:#6b7280;--bar:#2457d6;--bar2:#13a37f}
@media (prefers-color-scheme:dark){:root{--bg:#0f1318;--fg:#e8ebf0;--mut:#98a2b3;--card:#171c23;--line:#2a313b;--acc:#7aa2ff;
--high:#ff6b6b;--medium:#f0a63a;--low:#4cc3d6;--info:#9aa3b2;--bar:#7aa2ff;--bar2:#3ed3a8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 10px}
.sub{color:var(--mut);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:10px 0}
.top{display:flex;gap:16px;align-items:center;flex-wrap:wrap}
.score{width:92px;height:92px;border-radius:50%;display:flex;flex-direction:column;align-items:center;justify-content:center;border:6px solid var(--acc);font-weight:700}
.score b{font-size:28px;line-height:1}.score span{font-size:12px;color:var(--mut)}
.pills{display:flex;gap:8px;flex-wrap:wrap}.pill{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:13px}
.sev{display:inline-block;min-width:64px;text-align:center;border-radius:6px;padding:1px 8px;font-size:12px;font-weight:700;color:#fff;margin-right:8px}
.sev.high{background:var(--high)}.sev.medium{background:var(--medium)}.sev.low{background:var(--low)}.sev.info{background:var(--info)}
details{border:1px solid var(--line);border-radius:8px;background:var(--card);margin:8px 0;padding:8px 12px}
summary{cursor:pointer}code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}
.chip{display:inline-block;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:0 6px;margin:2px 3px 0 0;font-size:12px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:right;padding:5px 8px;border-bottom:1px solid var(--line)}
th:first-child,td:first-child,th.l,td.l{text-align:left}th{color:var(--mut);font-weight:600}
svg text{fill:var(--fg);font-size:11px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
.why{color:var(--mut);font-size:13px;margin:6px 0 0}
"""


def e(x) -> str:
    return html.escape(str(x))


def _bars(vals, labels, color, title, unit="%") -> str:
    if not len(vals):
        return ""
    W, H, pad = 460, 18 * len(vals) + 30, 70
    mx = max(vals) or 1
    out = ['<svg viewBox="0 0 %d %d" width="100%%" role="img" aria-label="%s">' % (W, H, e(title))]
    out.append('<text x="0" y="14" style="font-weight:600">%s</text>' % e(title))
    for i, (v, l) in enumerate(zip(vals, labels)):
        y = 24 + 18 * i
        w = (W - pad - 60) * v / mx
        out.append('<text x="0" y="%d">%s</text>' % (y + 11, e(l)))
        out.append('<rect x="%d" y="%d" width="%.1f" height="12" rx="2" fill="%s"/>' % (pad, y, max(w, 1), color))
        out.append('<text x="%.1f" y="%d">%.1f%s</text>' % (pad + w + 6, y + 11, v, unit))
    out.append("</svg>")
    return "".join(out)


def _heat(m) -> str:
    v = [int(u) for u in m.validators() if (m.weights[u] > 0).any()][:24]
    if len(v) < 2:
        return "<p class='sub'>Fewer than two validators have weights.</p>"
    S = cosine_matrix(m.weights[v])
    c, off = 22, 40
    n = len(v)
    Wd = off + c * n + 8
    out = ['<svg viewBox="0 0 %d %d" style="width:100%%;max-width:%dpx" role="img" aria-label="validator weight similarity">' % (Wd, Wd, min(Wd * 2, 620))]
    for i in range(n):
        out.append('<text x="%d" y="%d" text-anchor="end">%d</text>' % (off - 4, off + c * i + 15, v[i]))
        out.append('<text x="%d" y="%d" text-anchor="middle">%d</text>' % (off + c * i + c / 2, off - 6, v[i]))
        for j in range(n):
            s = float(S[i, j])
            a = max(0.0, (s - 0.5) / 0.5)
            out.append('<rect x="%d" y="%d" width="%d" height="%d" fill="var(--bar)" fill-opacity="%.2f"><title>uid %d vs %d: cosine %.3f</title></rect>'
                       % (off + c * j, off + c * i, c - 1, c - 1, a, v[i], v[j], s))
    out.append("</svg>")
    return "".join(out)


def render_html(rep) -> str:
    m = rep.metagraph
    p = m.params
    fl: List[str] = []
    fresh = rep.new_findings()
    for f in sorted(rep.findings, key=lambda f: (-sev_rank(f.severity), f.code)):
        r = RULES[f.code]
        chips = "".join('<span class="chip mono">uid %d</span>' % u for u in f.uids[:30])
        fl.append('<details%s><summary><span class="sev %s">%s</span><b>%s</b> %s%s &mdash; %s</summary>'
                  '<div>%s</div><p class="why"><b>Why it matters.</b> %s</p><p class="why"><b>What to do.</b> %s</p></details>'
                  % (" open" if f.severity == "high" else "", f.severity, f.severity.upper(), f.code,
                     "NEW " if rep.baseline is not None and any(f is x for x in fresh) else "", e(r.title),
                     e(f.message), chips, e(r.why), e(r.fix)))
    if not fl:
        fl.append('<div class="card">No findings. This snapshot passes every check.</div>')
    vrows = validator_rows(m, 16)
    vt = "".join("<tr><td>%d</td><td class='l mono'>%s</td><td>%.1f</td><td>%.3f</td><td>%.1f</td><td>%d</td><td>%d</td></tr>"
                 % (r["uid"], e(r["hotkey"][:12] + ".."), 100 * r["stake_share"], r["vtrust"],
                    100 * r["dividend_share"], r["age"], r["nnz"]) for r in vrows)
    v = m.validators()
    ss = share(m.stake[v])
    order = np.argsort(-ss)[:10]
    stake_bars = _bars([100 * float(ss[k]) for k in order], ["uid %d" % v[k] for k in order], "var(--bar)", "Validator stake share")
    mrows = [r for r in miner_rows(m, 10) if r["incentive"] > 0] or miner_rows(m, 3)
    inc_bars = _bars([100 * r["incentive"] for r in mrows], ["uid %d" % r["uid"] for r in mrows], "var(--bar2)", "Miner incentive share")
    cnt = "".join('<span class="pill">%s %d</span>' % (s, rep.count(s)) for s in ("high", "medium", "low", "info"))
    met = rep.metrics
    cards = [("Validator stake Nakamoto (50%)", met.get("validator_stake_nakamoto", "n/a")),
             ("Miner incentive Gini", "%.2f" % met["miner_incentive_gini"] if "miner_incentive_gini" in met else "n/a"),
             ("Mean validator trust", "%.2f" % met["mean_vtrust"] if "mean_vtrust" in met else "n/a"),
             ("Max validator weight similarity", "%.3f" % met.get("max_pairwise_cosine", 0)),
             ("Dead miner share", "%.0f%%" % (100 * met["dead_miner_share"]) if "dead_miner_share" in met else "n/a")]
    cardh = "".join('<div class="card"><div class="sub">%s</div><b style="font-size:20px">%s</b></div>' % (e(a), e(b)) for a, b in cards)
    prm = "".join("<tr><td class='l'>%s</td><td>%s</td></tr>" % (e(k), e(val)) for k, val in p.__dict__.items())
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>subnetlint report - subnet %d</title><style>%s</style></head><body><main>
<h1>subnetlint report: subnet %d %s</h1>
<div class="sub">network %s &middot; block %d &middot; %d neurons &middot; %d validators &middot; subnetlint %s</div>
<div class="card top"><div class="score"><b>%d</b><span>grade %s</span></div><div><div class="pills">%s</div>
<p class="sub" style="margin:8px 0 0">Read-only analysis of public chain state. Stake is subnet alpha plus weighted root TAO, after child-key delegation.</p></div></div>
<h2>Findings</h2>%s
<h2>Key metrics</h2><div class="grid">%s</div>
<h2>Distribution</h2><div class="grid"><div class="card">%s</div><div class="card">%s</div></div>
<h2>Validator weight similarity</h2><div class="card">%s<p class="sub">Cosine similarity of validator weight vectors. Dark cells off the diagonal are validators that score miners almost identically.</p></div>
<h2>Validators</h2><div class="card"><table><tr><th>uid</th><th class="l">hotkey</th><th>stake %%</th><th>vtrust</th><th>dividends %%</th><th>blocks since weights</th><th>weights set</th></tr>%s</table></div>
<h2>Hyperparameters</h2><div class="card"><table>%s</table></div>
</main></body></html>""" % (m.netuid, CSS, m.netuid, e(m.name), e(m.network), m.block, m.n, int(m.validator_permit.sum()), __version__,
                            rep.score, rep.grade, cnt, "".join(fl), cardh, stake_bars, inc_bars, _heat(m), vt, prm)
