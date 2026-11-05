"""Pure image helpers shared by the viewer and the exporter."""
from __future__ import annotations

import numpy as np


def auto_limits(a: np.ndarray, pct: tuple[float, float] = (0.1, 99.9)) -> tuple[float, float]:
    """Percentile window over tissue pixels (zeros are untouched background)."""
    v = a[a > 0] if (a > 0).any() else a.ravel()
    if v.size > 2_000_000:
        v = v[:: v.size // 1_000_000]
    lo, hi = np.percentile(v, pct)
    if hi <= lo:
        hi = lo + 1
    return float(lo), float(hi)


def normalize(a: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Float32 image scaled so lo -> 0 and hi -> 1, clipped."""
    return np.clip((a.astype(np.float32) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)


def to_8bit(a: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return (normalize(a, lo, hi) * 255.0 + 0.5).astype(np.uint8)


def merge_rgb(channels: dict[str, np.ndarray], limits: dict[str, tuple[float, float]],
              colors: dict[str, tuple[int, int, int]]) -> np.ndarray:
    """Additive colour merge of the given channels into an 8-bit RGB image."""
    first = next(iter(channels.values()))
    out = np.zeros(first.shape + (3,), np.float32)
    for name, a in channels.items():
        n = normalize(a, *limits[name])
        r, g, b = colors.get(name, (255, 255, 255))
        out[..., 0] += n * (r / 255.0)
        out[..., 1] += n * (g / 255.0)
        out[..., 2] += n * (b / 255.0)
    return (np.clip(out, 0, 1) * 255.0 + 0.5).astype(np.uint8)
