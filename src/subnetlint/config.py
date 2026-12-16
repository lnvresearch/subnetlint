from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Config:
    """Thresholds. Override any of them: ``lint(m, config=Config(copy_cosine=0.95))``."""

    copy_cosine: float = 0.98          # SL301 cluster threshold (cosine similarity)
    lag_cosine: float = 0.97           # SL302 min similarity to the other validator's old weights
    lag_margin: float = 0.02           # SL302 how much better than its own old weights
    min_copy_nnz: int = 3              # ignore vectors with fewer non-zero entries
    stale_blocks_factor: float = 1.0   # x activity_cutoff
    slow_tempo_factor: float = 3.0     # SL202: blocks since update > factor * tempo
    low_vtrust: float = 0.5
    weak_agreement: float = 0.7
    dead_share_medium: float = 0.5
    dead_share_low: float = 0.25
    churn_share: float = 0.3
    shared_ip_min: int = 3
