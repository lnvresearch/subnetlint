from __future__ import annotations

from typing import Dict, List

import numpy as np

from ..findings import Finding


def mask_ip(ep: str) -> str:
    host = ep.rsplit(":", 1)[0]
    if "." in host:
        a = host.split(".")
        return ".".join(a[:3] + ["x"])
    return host[:host.rfind(":")] + ":x]" if host.startswith("[") else host


def check(m, cfg):
    f, met = [], {}
    mi = m.miners()
    if len(mi) == 0:
        return f, met
    imm = m.age()[mi] < m.params.immunity_period
    earned = m.earned()
    inc = earned[mi]
    met["miners"] = int(len(mi))
    met["miners_immune_share"] = float(imm.mean())
    old = ~imm
    if old.sum() > 0:
        dead_mask = old & (inc <= 0)
        ds = float(dead_mask.sum() / old.sum())
        met["dead_miner_share"] = ds
        if ds >= cfg.dead_share_low:
            f.append(Finding("SL401", "medium" if ds >= cfg.dead_share_medium else "low",
                             "%d of %d miners past immunity (%.0f%%) earn zero incentive."
                             % (dead_mask.sum(), old.sum(), 100 * ds), [int(u) for u in mi[dead_mask]][:64],
                             {"share": round(ds, 4), "count": int(dead_mask.sum())}))
    ish = float((m.age() < m.params.immunity_period).mean())
    met["neurons_immune_share"] = ish
    if ish >= cfg.churn_share:
        f.append(Finding("SL402", "medium" if ish >= 0.5 else "low",
                         "%.0f%% of all neurons are still inside the %d-block immunity period."
                         % (100 * ish, m.params.immunity_period), [], {"share": round(ish, 4)}))
    # Retired, see findings.py. Kept for older snapshots so that archived reports reproduce.
    ina = (~m.active[mi]) & (inc > 0) & (m.owner_uids is None)
    if ina.any():
        f.append(Finding("SL403", "low", "%d miners flagged inactive still receive incentive." % ina.sum(),
                         [int(u) for u in mi[ina]][:64], {}))
    ax = m.axons if m.axons else [None] * m.n
    groups: Dict[str, List[int]] = {}
    for u in mi:
        ep = ax[u]
        if ep:
            groups.setdefault(ep.rsplit(":", 1)[0], []).append(int(u))
    big = {k: g for k, g in groups.items() if len(g) >= cfg.shared_ip_min}
    met["shared_ip_groups"] = len(big)
    if big:
        slots = sum(len(g) for g in big.values())
        inc_share = float(sum(earned[g].sum() for g in big.values()))
        worst = max(big.items(), key=lambda kv: len(kv[1]))
        f.append(Finding("SL404", "medium" if inc_share >= 0.25 else "low",
                         "%d IP addresses each serve %d or more miner slots (%d slots, %.1f%% of incentive); largest: %d slots on %s."
                         % (len(big), cfg.shared_ip_min, slots, 100 * inc_share, len(worst[1]), mask_ip(worst[0] + ":0")),
                         sorted(u for g in big.values() for u in g)[:64],
                         {"groups": len(big), "slots": slots, "incentive_share": round(inc_share, 4)}))
    noax = [int(u) for u in mi if earned[u] > 0 and not ax[u]]
    if noax and m.source != "synthetic":
        f.append(Finding("SL405", "info", "%d earning miners never served an endpoint." % len(noax), noax[:64], {}))
    return f, met
