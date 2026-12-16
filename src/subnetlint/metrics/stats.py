"""Small numeric helpers."""
from __future__ import annotations

import numpy as np


def gini(x) -> float:
    x = np.sort(np.asarray(x, dtype=float))
    n, s = len(x), x.sum()
    if n == 0 or s <= 0:
        return 0.0
    return float(2 * np.sum(np.arange(1, n + 1) * x) / (n * s) - (n + 1) / n)


def nakamoto(x, frac: float = 0.5) -> int:
    """Smallest number of holders whose combined share exceeds ``frac``."""
    x = np.sort(np.asarray(x, dtype=float))[::-1]
    s = x.sum()
    if s <= 0:
        return 0
    return int(np.searchsorted(np.cumsum(x) / s, frac, side="right") + 1)


def top_share(x, k: int = 1) -> float:
    x = np.sort(np.asarray(x, dtype=float))[::-1]
    s = x.sum()
    return float(x[:k].sum() / s) if s > 0 else 0.0


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(a @ b / (na * nb)) if na > 0 and nb > 0 else 0.0


def cosine_matrix(rows: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(rows, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    r = rows / norms
    return r @ r.T


def share(x) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    s = x.sum()
    return x / s if s > 0 else np.zeros_like(x)
