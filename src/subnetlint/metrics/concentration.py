from __future__ import annotations

import numpy as np

from ..findings import Finding
from .stats import gini, nakamoto, top_share


MINER_SLOT = 0.41            # share of the emission that goes to miners unless the owner changes it


def _withheld(m, v, tot, met):
    """SL104 when the owner's uids are known: what the chain burns or recycles, and what other validators keep."""
    own, earned = m.owner_uids, m.earned()
    others = [int(u) for u in v if u not in own]
    burned = float(earned[own].sum() / tot) if tot > 0 and own else 0.0
    kept = float(earned[others].sum() / tot) if tot > 0 and others else 0.0
    met["incentive_withheld"] = burned
    if burned + kept < 0.1:
        return []
    parts = []
    if burned > 0:
        daily = burned * m.alpha_per_day()[0]
        parts.append("%.0f%% of miner incentive goes to the subnet owner's hotkeys, where the chain burns or recycles it%s"
                     % (100 * burned, " (about {:,.0f} alpha a day)".format(daily) if daily >= 1 else ""))
    if kept >= 0.005:
        parts.append("%.0f%% goes to other validators" % (100 * kept))
    uids = [u for u in own + others if earned[u] > 0]
    # Snapshots from before 0.4.0 are judged as they were then.
    sev = "high" if burned + kept >= 0.9 and m.emission_split is not None else "medium" if burned + kept >= 0.5 else "low"
    return [Finding("SL104", sev, "; ".join(parts) + ".",
                    sorted(uids, key=lambda u: -earned[u])[:8],
                    {"share": round(burned + kept, 4), "withheld": round(burned, 4)})]


def _split(m, met):
    """SL106: how much of the subnet's new alpha is meant for miners at all, before anybody's incentive is computed."""
    burn, recycle, owner, vals, miners = m.emission_split
    reach = miners * (1.0 - met.get("incentive_withheld", 0.0))
    met.update(emission_to_miners=reach, emission_burned=burn + recycle, emission_elsewhere=m.emission_elsewhere)
    if miners >= MINER_SLOT / 2 and burn + recycle < 0.1:
        return []
    daily = m.alpha_per_day()[0]
    return [Finding("SL106", "high" if miners < MINER_SLOT / 10 else "medium" if miners < MINER_SLOT / 2 else "low",
                    "%s of the subnet's emission is set aside for miners (standard: 41%%), %s; validators get %.0f%%, the owner %.0f%%, and "
                    "%.0f%% is burned or recycled before anybody is paid.%s"
                    % ("None" if miners < 0.0005 else "%.0f%%" % (100 * miners), "about {:,.0f} alpha a day".format(daily),
                       100 * vals, 100 * owner, 100 * (burn + recycle),
                       " %.0f%% buys service credits (gamma) of other subnets." % (100 * m.emission_elsewhere) if m.emission_elsewhere >= 0.005 else ""), [],
                    {"miners": round(miners, 4), "missing": round(max(0.0, 1.0 - miners / MINER_SLOT), 4), "validators": round(vals, 4),
                     "owner": round(owner, 4), "burned": round(burn + recycle, 4)})]


def check(m, cfg):
    f, met = [], {}
    v = m.raters()
    vs = m.stake[v]
    earned = m.earned()
    if vs.sum() > 0 and not m.null_consensus:
        t1, nk = top_share(vs, 1), nakamoto(vs, 0.5)
        met.update(validator_stake_gini=gini(vs), validator_stake_top1=t1, validator_stake_nakamoto=nk)
        if t1 > 0.5 or nk == 1:
            sev = "high"
        elif nk == 2:
            sev = "medium"
        elif nk == 3:
            sev = "low"
        else:
            sev = None
        if sev:
            order = v[np.argsort(-vs)][:nk]
            f.append(Finding("SL101", sev,
                             "%s more than half of validator stake (top validator: %.0f%%)."
                             % ("1 validator holds" if nk == 1 else "%d validators together hold" % nk, 100 * t1), [int(u) for u in order],
                             {"top1_share": round(t1, 4), "nakamoto": nk}))
    tot = earned.sum()
    if m.owner_uids is not None:
        f += _withheld(m, v, tot, met)
    if m.emission_split is not None:
        f += _split(m, met)
    vshare = float(earned[v].sum() / tot) if tot > 0 else 0.0
    met["incentive_to_validators"] = vshare
    if vshare >= 0.1 and m.owner_uids is None:      # snapshots before 0.3.0 do not say which uids belong to the owner
        top = v[np.argsort(-m.incentive[v])][:3]
        f.append(Finding("SL104", "medium" if vshare >= 0.5 else "low",
                         "%.0f%% of all incentive goes to validator-permit neurons (largest: uid %d with %.0f%%), not to miners."
                         % (100 * vshare, int(top[0]), 100 * m.incentive[top[0]] / tot), [int(u) for u in top if m.incentive[u] > 0],
                         {"share": round(vshare, 4)}))
    mi = m.miners()
    inc = earned[mi]
    if inc.sum() > 0:
        t1, nk, g = top_share(inc, 1), nakamoto(inc, 0.5), gini(inc)
        earners = int((inc > 0).sum())
        met.update(miner_incentive_gini=g, miner_incentive_top1=t1, miner_incentive_nakamoto=nk,
                   miners_earning=earners, miners_total=int(len(mi)))
        sev = "high" if t1 > 0.5 else "medium" if (t1 > 0.25 or (earners < 5 and len(mi) > 20)) else None
        if sev:
            top = mi[np.argsort(-inc)][:max(nk, 1)]
            f.append(Finding("SL102", sev,
                             "Top miner takes %.0f%% of miner incentive; %d of %d miners earn anything (gini %.2f)."
                             % (100 * t1, earners, len(mi), g), [int(u) for u in top],
                             {"top1_share": round(t1, 4), "earners": earners, "gini": round(g, 3)}))
    d = m.dividends[v]
    if d.sum() > 0 and not m.null_consensus:
        t1 = top_share(d, 1)
        met["dividend_top1"] = t1
        if t1 > 0.7 and len(v) > 2:
            u = int(v[int(np.argmax(d))])
            f.append(Finding("SL103", "medium",
                             "Validator uid %d receives %.0f%% of all dividends." % (u, 100 * t1), [u],
                             {"top1_share": round(t1, 4)}))
    return f, met
