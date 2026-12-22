from __future__ import annotations

from ..findings import Finding


def check(m, cfg, copy_found: bool = False):
    p, f = m.params, []
    if p.commit_reveal is False:   # None means unknown, which is not a finding
        f.append(Finding("SL501", "medium" if copy_found else "low",
                         "Commit-reveal is disabled%s." % (" and copy-like weight patterns were found" if copy_found else ""),
                         [], {}))
    if p.tempo and p.activity_cutoff < p.tempo:
        f.append(Finding("SL502", "medium", "activity_cutoff (%d) is shorter than tempo (%d)." % (p.activity_cutoff, p.tempo), [], {}))
    if p.tempo and p.weights_rate_limit > p.tempo:
        f.append(Finding("SL503", "low", "weights_rate_limit (%d) is above tempo (%d)." % (p.weights_rate_limit, p.tempo), [], {}))
    if p.tempo and p.immunity_period < 2 * p.tempo:
        f.append(Finding("SL504", "medium", "immunity_period (%d) is under two tempos (%d)." % (p.immunity_period, 2 * p.tempo), [], {}))
    if p.min_allowed_weights > len(m.miners()) and len(m.miners()) > 0:
        f.append(Finding("SL505", "high", "min_allowed_weights (%d) exceeds the number of miner slots (%d)."
                         % (p.min_allowed_weights, len(m.miners())), [], {}))
    return f, {"commit_reveal": p.commit_reveal}
