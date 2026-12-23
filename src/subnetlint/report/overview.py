"""One static page over many subnets: inline CSS, no scripts, no external requests."""
from __future__ import annotations

from typing import Sequence

from .. import __version__
from ..findings import RULES, sev_rank
from .html import CSS, e

MORE = """
main{max-width:1120px}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}
.tiles .card{margin:0}.tiles b{font-size:26px;display:block;line-height:1.2}
.row{display:grid;grid-template-columns:minmax(140px,1.1fr) 58px minmax(210px,1.3fr) minmax(130px,1fr) minmax(130px,1fr) 100px;gap:12px;align-items:center}
.head{padding:4px 12px 4px 30px;color:var(--mut);font-size:12px;font-weight:600}
details.s{padding:6px 12px}details.s>summary{list-style:none;display:flex;gap:8px;align-items:center}
details.s>summary::-webkit-details-marker{display:none}details.s>summary::before{content:"\\25B8";color:var(--mut);width:10px}
details.s[open]>summary::before{content:"\\25BE"}details.s>summary>.row{flex:1}
.name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.num{font-variant-numeric:tabular-nums}
.track{display:block;height:6px;border-radius:3px;background:var(--line);margin-top:3px}.fill{display:block;height:6px;border-radius:3px;background:var(--bar)}
.f{margin:8px 0 0 18px;font-size:14px}.f .sev{min-width:62px}.cnt{font-size:12px;margin-right:8px;white-space:nowrap}
.cnt i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:4px}
i.high{background:var(--high)}i.medium{background:var(--medium)}i.low{background:var(--low)}
a{color:var(--acc)}:target{outline:2px solid var(--acc)}
@media (max-width:820px){.head{display:none}.row{grid-template-columns:1fr 1fr}.name,.fnd{grid-column:1/-1}
.row>[data-l]::before{content:attr(data-l);display:block;color:var(--mut);font-size:12px}}
"""


def _bar(share, note: str = "") -> str:
    if share is None:
        return '<span class="sub">%s</span>' % e(note)
    pct = 100 * min(max(share, 0.0), 1.0)
    return '<span class="num">%.0f%%</span><span class="track"><span class="fill" style="width:%.1f%%"></span></span>' % (pct, pct)


def to_miners(m):
    """Share of the subnet's emission that reaches miners: what is set aside for them, less what the owner's hotkeys get of it.

    None if nobody has incentive, or if the snapshot does not say how the emission is split.
    """
    earned = m.earned()
    if m.emission_split is None or earned.sum() <= 0:
        return None
    return float(m.emission_split[4] * earned[m.miners()].sum() / earned.sum())


def _row(rep) -> str:
    m = rep.metagraph
    cnt = "".join('<span class="cnt"><i class="%s"></i>%d %s</span>' % (s, rep.count(s), s) for s in ("high", "medium", "low") if rep.count(s))
    mi = m.miners()
    fl = "".join('<div class="f"><span class="sev %s">%s</span><a class="mono" href="#%s">%s</a> %s</div>'
                 % (f.severity, f.severity.upper(), f.code, f.code, e(f.message))
                 for f in sorted(rep.findings, key=lambda f: (-sev_rank(f.severity), f.code)))
    top = _bar(None, "one decides (Null)") if m.null_consensus else _bar(rep.metrics.get("validator_stake_top1"), "no stake")
    return ('<details class="s" id="sn%d"><summary><span class="row"><span class="name"><b>SN%d</b> %s</span>'
            '<span class="num" data-l="Score"><b>%d</b> %s</span><span class="fnd">%s</span><span data-l="Largest validator\'s stake">%s</span>'
            '<span data-l="Emission that reaches miners">%s</span><span class="num" data-l="Miners earning">%d of %d</span></span></summary>%s<p class="sub f">Block %d. Same report: '
            '<code>subnetlint scan --netuid %d --block %d%s</code></p></details>'
            % (m.netuid, m.netuid, e(m.name), rep.score, rep.grade, cnt or "no findings", top, _bar(to_miners(m), "not known"),
               int((m.earned()[mi] > 0).sum()), len(mi), fl or '<div class="f">No findings.</div>', m.block, m.netuid, m.block,
               "" if m.network == "finney" else " --network " + e(m.network if m.network != "custom" else "URL")))


def render_overview(reports: Sequence) -> str:
    ms = [r.metagraph for r in reports]
    yuma = [r for r in reports if not r.metagraph.null_consensus]
    whale = sum((r.metrics.get("validator_stake_top1") or 0) > 0.5 for r in yuma)
    little = sum(x is not None and x < 0.041 for x in map(to_miners, ms))
    same = sum(any(f.code == "SL301" and f.severity == "high" for f in r.findings) for r in reports)
    stale = sum(any(f.code == "SL201" and f.severity == "high" for f in r.findings) for r in reports)
    tiles = [("%d of %d" % (whale, len(yuma)), "Yuma subnets where one validator holds more than half of the validator stake"),
             ("%d of %d" % (little, len(ms)), "subnets where miners get less than a tenth of the usual 41% of the emission"),
             ("%d of %d" % (same, len(ms)), "subnets where validators with a third or more of the stake publish near-identical weights"),
             ("%d of %d" % (stale, len(ms)), "subnets where a quarter or more of the validator stake has stopped voting")]
    used = sorted({f.code for r in reports for f in r.findings})
    rules = "".join('<div class="card" id="%s"><b class="mono">%s</b> <b>%s</b><p class="why">%s</p><p class="why"><b>What to do.</b> %s</p></div>'
                    % (c, c, e(RULES[c].title), e(RULES[c].why), e(RULES[c].fix)) for c in used)
    span = "block %d" % ms[0].block if len({m.block for m in ms}) == 1 else "blocks %d to %d" % (min(m.block for m in ms), max(m.block for m in ms))
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bittensor subnet health: %d subnets</title><style>%s%s</style></head><body><main>
<h1>Bittensor subnet health</h1>
<div class="sub">%d subnets &middot; network %s &middot; %s &middot; subnetlint %s &middot; read-only analysis of public chain state</div>
<div class="tiles">%s</div>
<p class="sub">Open a subnet to see its findings. They are patterns in public data at one moment, not accusations; most have benign explanations,
which the rules below name.</p>
<div class="head row"><span>Subnet</span><span>Score</span><span>Findings</span><span>Largest validator's stake</span><span>Emission that reaches miners</span><span>Miners earning</span></div>
%s
<h2>Rules</h2>%s
</main></body></html>""" % (len(ms), CSS, MORE, len(ms), e(ms[0].network), span, __version__,
                            "".join('<div class="card"><b>%s</b><span class="sub">%s</span></div>' % (e(a), e(b)) for a, b in tiles),
                            "\n".join(_row(r) for r in sorted(reports, key=lambda r: r.metagraph.netuid)), rules)
