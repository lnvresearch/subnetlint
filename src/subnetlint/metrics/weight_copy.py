from __future__ import annotations

from typing import Dict, List

import numpy as np

from ..findings import Finding
from .stats import cosine, cosine_matrix, share


def _clusters(sim: np.ndarray, thr: float) -> List[List[int]]:
    n = len(sim)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        for j in range(i + 1, n):
            if sim[i, j] >= thr:
                parent[find(i)] = find(j)
    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [g for g in groups.values() if len(g) > 1]


def identical_core(sim: np.ndarray, stake: np.ndarray, thr: float = 0.999) -> List[int]:
    """The members of the group with the most stake in which every pair is at least ``thr`` alike."""
    best: List[int] = []
    for i in range(len(sim)):
        group = [i]
        for j in np.argsort(-stake, kind="stable"):
            if j != i and (sim[j, group] >= thr).all():
                group.append(int(j))
        if len(group) > 1 and stake[group].sum() > stake[best].sum():
            best = group
    return sorted(best)


def similar_clusters(m, cfg):
    v = m.raters()
    keep = [int(u) for u in v if (m.weights[u] > 0).sum() >= cfg.min_copy_nnz]
    if len(keep) < 2:
        return [], np.zeros((0, 0)), []
    sim = cosine_matrix(m.weights[keep])
    return _clusters(sim, cfg.copy_cosine), sim, keep


def check(m, cfg, prev=None):
    f, met = [], {}
    cl, sim, keep = similar_clusters(m, cfg)
    v = m.raters()
    stake_share = dict(zip(v.tolist(), share(m.stake[v])))
    met["copy_clusters"] = len(cl)
    for g in cl:
        uids = [keep[i] for i in g]
        sub = sim[np.ix_(g, g)]
        mn = float(sub[np.triu_indices(len(g), 1)].min())
        s = float(sum(stake_share[u] for u in uids))
        exact = mn >= 0.999
        core = g if exact else [g[i] for i in identical_core(sub, np.array([stake_share[u] for u in uids]))]
        if m.owner_uids is None and not exact:      # snapshots before 0.3.0 are judged as they were then
            core = []
        s_core = float(sum(stake_share[keep[i]] for i in core))
        sev = "high" if core and s_core >= 1 / 3 else "medium" if (exact or s >= 0.2) else "low"
        some = "" if exact or not core else ", %d of them (%.1f%%) practically identical" % (len(core), 100 * s_core)
        f.append(Finding("SL301", sev,
                         "%d validators publish %s weights (min pairwise cosine %.4f), together %.1f%% of validator stake%s; consistent with weight copying, one entity running several hotkeys, a shared scoring service, or scoring that gives every validator the same result."
                         % (len(uids), "practically identical" if exact else "similar", mn, 100 * s, some), uids,
                         dict({"min_cosine": round(mn, 5), "stake_share": round(s, 4)},
                              **({} if exact or not core else {"identical_uids": [keep[i] for i in core], "identical_stake_share": round(s_core, 4)}))))
    met["max_pairwise_cosine"] = float(np.max(sim[np.triu_indices(len(sim), 1)])) if len(sim) > 1 else 0.0
    if prev is not None:
        f.extend(lagged(m, prev, cfg))
    return f, met


def lagged(cur, prev, cfg) -> List[Finding]:
    """SL302: validator j's new weights equal validator i's *old* weights."""
    out: List[Finding] = []
    pk = {h: i for i, h in enumerate(prev.hotkeys)}
    ck = {h: i for i, h in enumerate(cur.hotkeys)}
    common = [h for h in cur.hotkeys if h in pk]
    if len(common) < 5:
        return out
    ci = np.array([ck[h] for h in common])
    pi = np.array([pk[h] for h in common])
    cv = {cur.hotkeys[u]: u for u in cur.raters()}
    pv = {prev.hotkeys[u]: u for u in prev.raters()}
    vh = [h for h in common if h in cv and h in pv]
    cw = {h: cur.weights[cv[h]][ci] for h in vh}
    pw = {h: prev.weights[pv[h]][pi] for h in vh}
    stake = {h: cur.stake[cv[h]] for h in vh}
    tot = sum(stake.values()) or 1.0
    for j in vh:
        if (cw[j] > 0).sum() < cfg.min_copy_nnz:
            continue
        own = cosine(cw[j], pw[j])
        best, bi = 0.0, None
        for i in vh:
            if i == j or (pw[i] > 0).sum() < cfg.min_copy_nnz:
                continue
            if cosine(cw[i], pw[i]) > 0.99:       # victim did not move: lag is unobservable
                continue
            s = cosine(cw[j], pw[i])
            if s > best:
                best, bi = s, i
        if bi is not None and best >= cfg.lag_cosine and best - own >= cfg.lag_margin:
            sh = stake[j] / tot
            dv = float(cur.dividends[cv[j]])
            out.append(Finding("SL302", "high" if dv >= 0.1 else "medium",
                               "Validator uid %d's new weights match uid %d's previous weights (cosine %.3f) better than its own previous weights (%.3f)."
                               % (cv[j], cv[bi], best, own), [cv[j], cv[bi]],
                               {"cosine_to_victim_previous": round(best, 4), "cosine_to_own_previous": round(own, 4),
                                "stake_share": round(float(sh), 4), "dividend_share": round(dv, 4)}))
    return out
