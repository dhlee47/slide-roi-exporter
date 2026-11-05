"""Local refinement of one ROI on one slide.

The global registration fits the whole section, so the ROI can sit a little off when sections were cut at
slightly different depths or have shrunk differently.  Here the reference ROI (with some margin) is compared
with what the target slide shows at the globally predicted position, using fine internal structure (cell
density, high-pass filtered) instead of the tissue outline, and a small shift and rotation are searched.

The correction is expressed in the target slide's own frame: the crop centre moves by (dx, dy) um and the
crop turns by drot degrees, which is exactly what geometry.target_pose adds on top of the global transform.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from . import geometry

LOCAL_PITCH_UM = 5.0
MAX_SHIFT_UM = 800.0
MAX_TURN_DEG = 6.0
MIN_GAIN = 0.15                 # the match must improve by this much ...
MIN_AFTER = 0.40                # ... and reach this similarity, or the global placement is kept


@dataclass
class Local:
    dx_um: float = 0.0
    dy_um: float = 0.0
    drot_deg: float = 0.0
    before: float = 0.0          # similarity at the global placement
    after: float = 0.0           # similarity after the correction

    def as_list(self) -> list[float]:
        return [self.dx_um, self.dy_um, self.drot_deg, self.before, self.after]


COARSE = (8.0, 40.0)        # (smoothing, background) in 5 um pixels: capture range
FINE = (3.0, 16.0)


def features(a: np.ndarray, scale: tuple[float, float] = FINE) -> np.ndarray:
    """Band-pass, locally normalised nuclear-density map of a raw crop (zeros stay zero).

    Single nuclei differ from animal to animal, but dense bands such as the granule cell layers do not, so
    the map is smoothed to about the width of a layer and the slowly varying background removed.
    """
    sm, bg = scale
    a = a.astype(np.float32)
    valid = (a > 0).astype(np.float32)
    x = cv2.GaussianBlur(np.sqrt(a), (0, 0), sm)
    bp = x - cv2.GaussianBlur(x, (0, 0), bg)
    sd = np.sqrt(cv2.GaussianBlur(bp * bp, (0, 0), 2 * bg)) + 1e-3 * max(float(x.max()), 1.0)
    f = np.clip(bp / sd, -3, 3) * cv2.erode(valid, np.ones((9, 9), np.uint8))
    return f.astype(np.float32)


class RegionReader:
    """Raw crops of one channel of a Region, read at the coarse level nearest LOCAL_PITCH_UM."""

    def __init__(self, region, channel: int):
        self.region, self.channel = region, channel
        ps = region.um_per_px
        self.level = int(min(max(round(math.log2(LOCAL_PITCH_UM / ps)), 0), region.n_levels - 1))
        self.src_pitch = ps * 2 ** self.level

    def crop(self, cx, cy, rot, flip, w_um, h_um) -> np.ndarray:
        w, h = geometry.out_size_px(w_um, h_um, LOCAL_PITCH_UM)
        m = geometry.roi_matrix(cx, cy, w_um, h_um, rot, flip, LOCAL_PITCH_UM, (self.src_pitch, self.src_pitch))
        return geometry.extract(self.region, self.channel, m, w, h, level=self.level).astype(np.float32)


class ArrayReader:
    """Same interface over an in-memory image (used by the tests)."""

    class _R:
        def __init__(self, img):
            self.img = img
            self.height, self.width = img.shape
            self.ets = type("E", (), {"dtype": img.dtype})()

        def level_size(self, level):
            return self.width, self.height

        def read(self, level, channel, x0, y0, w, h):
            return self.img[y0:y0 + h, x0:x0 + w]

    def __init__(self, img: np.ndarray, pitch_um: float):
        self.region, self.src_pitch = self._R(img), pitch_um

    def crop(self, cx, cy, rot, flip, w_um, h_um) -> np.ndarray:
        w, h = geometry.out_size_px(w_um, h_um, LOCAL_PITCH_UM)
        m = geometry.roi_matrix(cx, cy, w_um, h_um, rot, flip, LOCAL_PITCH_UM, (self.src_pitch, self.src_pitch))
        return geometry.extract(self.region, 0, m, w, h, level=0).astype(np.float32)


def _score(ref: np.ndarray, tgt: np.ndarray, wgt: np.ndarray) -> float:
    d = math.sqrt(float((wgt * ref * ref).sum()) * float((wgt * tgt * tgt).sum()))
    return float((wgt * ref * tgt).sum() / d) if d > 1e-9 else 0.0


def refine_roi(ref_raw: np.ndarray, tgt_reader, pose: tuple[float, float, float, bool],
               w_um: float, h_um: float) -> Local:
    """Find the shift and turn of the target crop that best match `ref_raw` (raw reference crop).

    pose = (cx, cy, rot, flip) is the global placement of the ROI on the target slide; w_um and h_um are the
    size of the window that produced ref_raw (the ROI plus a margin).  Two passes: a smooth map with a wide
    capture range, then a sharper one for the final position.
    """
    cx, cy, rot, flip = pose
    hh, ww = ref_raw.shape
    wgt = cv2.createHanningWindow((ww, hh), cv2.CV_32F)
    fx = -1.0 if flip else 1.0
    refs = {sc: features(ref_raw, sc) for sc in (COARSE, FINE)}

    def target(dx, dy, e, sc):
        return features(tgt_reader.crop(cx + dx, cy + dy, rot + e, flip, w_um, h_um), sc)

    def score(dx, dy, e, sc):
        return _score(refs[sc], target(dx, dy, e, sc), wgt)

    def step(sc, e, dx0, dy0):
        """One phase-correlation shift update at turn e from offset (dx0, dy0); None if out of range."""
        (sx, sy), _ = cv2.phaseCorrelate(refs[sc].copy(), target(dx0, dy0, e, sc), wgt.copy())
        a = math.radians(rot + e)
        c, s = math.cos(a), math.sin(a)
        px, py = fx * sx * LOCAL_PITCH_UM, sy * LOCAL_PITCH_UM
        nx, ny = dx0 + c * px - s * py, dy0 + s * px + c * py
        if math.hypot(nx, ny) > MAX_SHIFT_UM:
            return None
        return score(nx, ny, e, sc), nx, ny, e

    base_c, base_f = score(0, 0, 0, COARSE), score(0, 0, 0, FINE)
    best = (base_c, 0.0, 0.0, 0.0)
    # Coarse pass: slide the reference over a target crop enlarged by the search range (exhaustive and
    # normalised, so a faint or repetitive pattern cannot send it to a wrong peak the way phase correlation can).
    pad = int(MAX_SHIFT_UM / LOCAL_PITCH_UM)
    for e in (-4.0, -2.0, 0.0, 2.0, 4.0):
        big = features(tgt_reader.crop(cx, cy, rot + e, flip, w_um + 2 * MAX_SHIFT_UM, h_um + 2 * MAX_SHIFT_UM),
                       COARSE)
        res = cv2.matchTemplate(big, refs[COARSE], cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        ox, oy = loc[0] - (big.shape[1] - ww) / 2.0, loc[1] - (big.shape[0] - hh) / 2.0
        a_ = math.radians(rot + e)
        c_, s_ = math.cos(a_), math.sin(a_)
        px, py = fx * ox * LOCAL_PITCH_UM, oy * LOCAL_PITCH_UM
        nx, ny = c_ * px - s_ * py, s_ * px + c_ * py
        if math.hypot(nx, ny) <= MAX_SHIFT_UM:
            v = score(nx, ny, e, COARSE)
            if v > best[0]:
                best = (v, nx, ny, e)
    def solve(sc, e, dx, dy, n=2):
        """Alternate phase-correlation updates at turn e; keep the best-scoring offset seen."""
        out = (score(dx, dy, e, sc), dx, dy, e)
        for _ in range(n):
            r = step(sc, e, out[1], out[2])
            if r is None or r[0] <= out[0] + 1e-6:
                break
            out = r
        return out

    def polish(r, steps=(12.0, 6.0, 3.0)):
        """Pattern search of the shift around r at its turn: the score is sharp at fine scale."""
        cur_ = r
        for st in steps:
            for _ in range(4):
                moved = False
                for ddx, ddy in ((st, 0), (-st, 0), (0, st), (0, -st), (st, st), (-st, -st), (st, -st), (-st, st)):
                    nx, ny = cur_[1] + ddx, cur_[2] + ddy
                    if math.hypot(nx, ny) > MAX_SHIFT_UM:
                        continue
                    v = score(nx, ny, cur_[3], FINE)
                    if v > cur_[0] + 1e-4:
                        cur_, moved = (v, nx, ny, cur_[3]), True
                if not moved:
                    break
        return cur_

    cands = [solve(FINE, best[3], best[1], best[2])]
    for e in np.arange(-5.0, 5.01, 1.0):                        # whole-degree turns, shift solved at each
        if abs(e) <= MAX_TURN_DEG:
            cands.append(solve(FINE, float(e), best[1], best[2]))
    cands.sort(key=lambda c: -c[0])
    cur = max((polish(c) for c in cands[:3]), key=lambda c: c[0])
    for de in (-0.5, 0.5):
        r = polish(solve(FINE, cur[3] + de, cur[1], cur[2]), steps=(3.0,))
        if r[0] > cur[0]:
            cur = r
    fine = cur
    s_f, dx, dy, e = fine
    after_c = score(dx, dy, e, COARSE)
    if s_f < base_f or after_c < base_c + MIN_GAIN or after_c < MIN_AFTER:
        return Local(0.0, 0.0, 0.0, base_c, base_c)
    return Local(dx, dy, e, base_c, after_c)


def window_um(roi) -> tuple[float, float]:
    """Comparison window: the ROI with a 50% margin, never smaller than 800 um."""
    return max(1.5 * roi.width_um, 800.0), max(1.5 * roi.height_um, 800.0)
