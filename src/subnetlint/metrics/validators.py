from __future__ import annotations

import numpy as np

from ..findings import Finding
from .stats import share


def _sev_by_share(s: float) -> str:
    return "high" if s >= 0.1 else "medium" if s >= 0.01 else "low"


def check_null(m, cfg):
    """Null consensus: only the validator with the most stake counts, so only its weights are worth checking."""
    u = int(np.argmax(m.stake))
    age = int(m.block - m.last_update[u])
    f = [Finding("SL105", "medium", "This subnet runs Null consensus: uid %d alone decides what miners earn, using weights "
                 "it set %d blocks ago." % (u, age), [u], {"age_blocks": age})]
    if m.weights[u].sum() == 0:
        f.append(Finding("SL203", "high", "The deciding validator (uid %d) has no weights set, so incentive is split "
                         "evenly over every uid." % u, [u], {}))
    elif age > m.params.activity_cutoff:
        f.append(Finding("SL201", "high", "The deciding validator (uid %d) has not set weights for %d blocks (activity "
                         "cutoff %d); its old weights still decide what miners earn." % (u, age, m.params.activity_cutoff), [u],
                         {"max_age_blocks": age}))
    return f, {"deciding_validator": u}


def check(m, cfg):
    if m.null_consensus:
        return check_null(m, cfg)
    f, met = [], {}
    v = m.validators()
    if len(v) == 0:
        return f, met
    st = share(m.stake[v])
    stale_age = m.block - m.last_update[v]
    p = m.params
    cutoff = p.activity_cutoff * cfg.stale_blocks_factor

    stale = stale_age > cutoff
    met["validators"] = int(len(v))
    met["validators_stale"] = int(stale.sum())
    met["stale_stake_share"] = float(st[stale].sum())
    if stale.any() and m.stake[v][stale].sum() > 0:
        s = float(st[stale].sum())
        sev = "high" if (stale.all() or s >= 0.25) else _sev_by_share(s)
        f.append(Finding("SL201", sev,
                         "%d of %d validators have not set weights for more than %d blocks, holding %.1f%% of validator stake."
                         % (stale.sum(), len(v), cutoff, 100 * s), [int(u) for u in v[stale]],
                         {"stake_share": round(s, 4), "max_age_blocks": int(stale_age.max())}))

    slow = (~stale) & (stale_age > cfg.slow_tempo_factor * p.tempo) & (m.stake[v] > 0)
    if slow.any():
        s = float(st[slow].sum())
        f.append(Finding("SL202", "medium" if s >= 0.2 else "low",
                         "%d validators last set weights more than %d blocks ago (%.1f%% of stake)."
                         % (slow.sum(), cfg.slow_tempo_factor * p.tempo, 100 * s), [int(u) for u in v[slow]],
                         {"stake_share": round(s, 4)}))

    rows = m.weights[v]
    empty = (rows.sum(1) == 0) & (m.stake[v] > 0) & ~stale
    if empty.any():
        s = float(st[empty].sum())
        f.append(Finding("SL203", "medium" if s >= 0.05 else "low",
                         "%d permitted validators with stake have no weights set (%.1f%% of stake)."
                         % (empty.sum(), 100 * s), [int(u) for u in v[empty]], {"stake_share": round(s, 4)}))

    vt = m.validator_trust[v]
    low = (vt < cfg.low_vtrust) & (st >= 0.02) & ~stale & ~empty
    if low.any():
        f.append(Finding("SL204", "medium",
                         "%d validators with >=2%% stake have validator trust below %.2f (their weights are largely clipped)."
                         % (low.sum(), cfg.low_vtrust), [int(u) for u in v[low]],
                         {"vtrust": [round(float(x), 3) for x in vt[low]]}))
    live = ~stale & ~empty
    if live.sum() >= 3 and m.stake[v][live].sum() > 0:
        mv = float(np.average(vt[live], weights=m.stake[v][live]))
        met["mean_vtrust"] = mv
        if mv < cfg.weak_agreement:
            f.append(Finding("SL205", "medium" if mv < 0.5 else "low",
                             "Stake-weighted mean validator trust is %.2f: validators disagree about miner quality." % mv,
                             [], {"mean_vtrust": round(mv, 3)}))

    mi = m.miners()
    lazy = []
    for k, u in enumerate(v):
        row = m.weights[u]
        nz = row[row > 0]
        if len(nz) == 0 or stale[k]:
            continue
        if len(nz) == 1 and int(np.argmax(row)) in (m.owner_uids or ()):
            continue                                  # a vote to burn, reported by SL104
        if len(nz) == 1 and len(mi) > 5:
            lazy.append((int(u), "single target"))
        elif len(nz) >= max(5, 0.9 * len(mi)) and nz.max() / nz.min() < 1.05:
            lazy.append((int(u), "uniform"))
    if lazy:
        ush = float(sum(share(m.stake[v])[list(v).index(u)] for u, _ in lazy))
        f.append(Finding("SL206", "medium" if ush >= 0.05 else "low",
                         "%d validators publish degenerate weights (%s)."
                         % (len(lazy), ", ".join(sorted({k for _, k in lazy}))), [u for u, _ in lazy],
                         {"stake_share": round(ush, 4)}))

    ratio_bad = []
    ms = share(m.stake[v])
    dv = share(m.dividends[v])
    for k, u in enumerate(v):
        if ms[k] >= 0.03 and dv[k] < 0.25 * ms[k] and not stale[k] and not empty[k]:
            ratio_bad.append(int(u))
    if ratio_bad:
        f.append(Finding("SL601", "low",
                         "%d validators earn less than a quarter of the dividends their stake share suggests."
                         % len(ratio_bad), ratio_bad, {}))
    met["validator_emission_share"] = float(m.emission[v].sum() / m.emission.sum()) if m.emission.sum() > 0 else 0.0
    return f, met
