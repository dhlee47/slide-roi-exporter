"""Automatic ROI placement: find the flip, rotation and shift that map a reference slide onto another.

Scale is fixed (same scanner, same objective), so the search is over a rigid motion plus an optional
mirror.  Coarse stage: FFT cross-correlation of tissue feature maps over a grid of angles (both
mirror states).  Fine stage: refine angle and shift of the best few candidates with phase correlation.

Convention: points map reference -> target as  p_t = A p_r + b  with  A = R(theta) F  (F mirrors x
when `flip`), in micrometres, y pointing down (same as geometry.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from scipy import fft as sfft

COARSE_PITCH_UM = 40.0
FINE_PITCH_UM = 10.0
COARSE_STEP_DEG = 8.0


@dataclass
class Features:
    img: np.ndarray               # float32 tissue feature map, cropped to the tissue bounding box
    pitch_um: float               # micrometres per pixel of `img`
    origin_px: tuple[int, int]    # where the crop starts in the full level image (x, y)


@dataclass
class RegResult:
    flip: bool
    theta_deg: float
    bx_um: float
    by_um: float
    score: float                  # normalised correlation, about 0..1
    margin: float                 # score minus best alternative orientation
    confidence: float             # 0..1, what the UI shows

    def matrix(self) -> np.ndarray:
        return rot_flip(self.theta_deg, self.flip)

    def apply(self, x_um: float, y_um: float) -> tuple[float, float]:
        a = self.matrix()
        p = a @ np.array([x_um, y_um]) + np.array([self.bx_um, self.by_um])
        return float(p[0]), float(p[1])


def rot_flip(theta_deg: float, flip: bool) -> np.ndarray:
    t = math.radians(theta_deg)
    c, s = math.cos(t), math.sin(t)
    f = np.diag([-1.0 if flip else 1.0, 1.0])
    return np.array([[c, -s], [s, c]]) @ f


# -- features ---------------------------------------------------------------------------------

def features_from_array(a: np.ndarray, pitch_um: float) -> Features:
    """Tissue feature map from a coarse-level DAPI (or other) image; zeros are empty background."""
    x = cv2.GaussianBlur(np.sqrt(a.astype(np.float32)), (0, 0), 1.5)
    v = x[x > 0]
    if v.size < 100:
        raise ValueError("no tissue signal found for registration")
    hi = float(np.percentile(v, 99.5))
    x8 = np.clip(x / max(hi, 1e-6) * 255.0, 0, 255).astype(np.uint8)
    t, _ = cv2.threshold(x8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = (x8 > t).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n > 1:
        areas = stats[1:, cv2.CC_STAT_AREA]
        keep = [i + 1 for i, ar in enumerate(areas) if ar >= 0.02 * areas.max()]
        mask = np.isin(lab, keep).astype(np.uint8)
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        raise ValueError("no tissue found for registration")
    m = 4
    x0, x1 = max(xs.min() - m, 0), min(xs.max() + m + 1, mask.shape[1])
    y0, y1 = max(ys.min() - m, 0), min(ys.max() + m + 1, mask.shape[0])
    mk = mask[y0:y1, x0:x1].astype(np.float32)
    dens = np.clip(x[y0:y1, x0:x1] / max(hi, 1e-6), 0, 1) * mk
    inside = dens[mk > 0]
    dens = np.clip(dens / max(float(np.percentile(inside, 99)), 1e-6), 0, 1) if inside.size else dens
    feat = 0.5 * cv2.GaussianBlur(mk, (0, 0), 2.0) + 0.5 * dens
    return Features(feat.astype(np.float32), pitch_um, (int(x0), int(y0)))


def make_features(region, channel: int, pitch_um: float = FINE_PITCH_UM) -> Features:
    """Read one channel of a region at the level closest to `pitch_um` and build its features."""
    ps = region.um_per_px
    lvl = int(min(max(round(math.log2(pitch_um / ps)), 0), region.n_levels - 1))
    w, h = region.level_size(lvl)
    a = region.read(lvl, channel, 0, 0, w, h)
    return features_from_array(a, ps * 2 ** lvl)


def registration_channel(region) -> int:
    """DAPI if the scan has it, otherwise the first channel."""
    for i, n in enumerate(region.channel_names):
        if "dapi" in n.lower():
            return i
    return 0


def _down(f: Features, factor: float) -> Features:
    h, w = f.img.shape
    img = cv2.resize(f.img, (max(8, round(w / factor)), max(8, round(h / factor))), interpolation=cv2.INTER_AREA)
    return Features(img, f.pitch_um * factor, f.origin_px)


# -- core -------------------------------------------------------------------------------------

def _fast(n: int) -> int:
    return sfft.next_fast_len(int(n), real=True)


def _warp(t: np.ndarray, a: np.ndarray, b: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """B(q) = T(A q + b) on a (w, h) grid (inverse mapping, zero outside)."""
    m = np.hstack([a, b.reshape(2, 1)]).astype(np.float64)
    return cv2.warpAffine(t, m, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    d = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    return float((a * b).sum() / d) if d > 0 else 0.0


def _coarse(ref: Features, tgt: Features, step: float):
    """Every (flip, angle) scored by the peak of the FFT cross-correlation. Returns candidate list."""
    hr, wr = ref.img.shape
    ht, wt = tgt.img.shape
    side = _fast(1.25 * (max(wr, hr) + max(wt, ht)))
    oc = np.array([(side - wr) // 2, (side - hr) // 2], float)
    can = np.zeros((side, side), np.float32)
    can[int(oc[1]):int(oc[1]) + hr, int(oc[0]):int(oc[0]) + wr] = ref.img
    a = can - can.mean()
    fa = sfft.rfft2(a, workers=2)
    na = math.sqrt(float((a * a).sum()))
    cr = np.array([wr / 2.0, hr / 2.0])
    ct = np.array([wt / 2.0, ht / 2.0])
    out = []
    for flip in (False, True):
        for theta in np.arange(0.0, 360.0, step):
            A = rot_flip(theta, flip)
            b0 = ct - A @ cr                           # centres aligned
            # canvas pixel q_c holds reference pixel q_c - oc
            bt = b0 - A @ oc
            B = _warp(tgt.img, A, bt, (side, side))
            bb = B - B.mean()
            nb = math.sqrt(float((bb * bb).sum()))
            if nb <= 0:
                continue
            corr = sfft.irfft2(fa * np.conj(sfft.rfft2(bb, workers=2)), s=(side, side), workers=2)
            k = int(np.argmax(corr))
            sy, sx = divmod(k, side)
            sx = sx - side if sx > side // 2 else sx
            sy = sy - side if sy > side // 2 else sy
            score = float(corr[sy % side, sx % side]) / (na * nb)
            s = np.array([sx, sy], float)
            out.append((score, flip, float(theta), b0 - A @ s))
    out.sort(key=lambda r: -r[0])
    return out


def _top_distinct(cands, n=3, min_sep=20.0):
    chosen = []
    for c in cands:
        if all(c[1] != d[1] or abs((c[2] - d[2] + 180) % 360 - 180) > min_sep for d in chosen):
            chosen.append(c)
        if len(chosen) == n:
            break
    return chosen


def _fine_eval(ref: Features, tgt: Features, flip: bool, theta: float, b_guess: np.ndarray,
               cr: np.ndarray):
    """Score one orientation: pre-shift by b_guess (valid for the reference centre), then refine the shift."""
    hr, wr = ref.img.shape
    A = rot_flip(theta, flip)
    return A, b_guess, _ncc(ref.img, _warp(tgt.img, A, b_guess, (wr, hr)))


def _refine_shift(ref: Features, tgt: Features, A: np.ndarray, b: np.ndarray):
    hr, wr = ref.img.shape
    B = _warp(tgt.img, A, b, (wr, hr))
    win = cv2.createHanningWindow((wr, hr), cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(ref.img.astype(np.float32), B.astype(np.float32), win)
    # phaseCorrelate returns the shift of B relative to ref: B(q) ~ ref(q - d)  =>  T(A q + b) ~ ref(q - d)
    # so the corrected map is  A (q + d) + b
    b2 = b + A @ np.array([dx, dy])
    return b2, _ncc(ref.img, _warp(tgt.img, A, b2, (wr, hr)))


def register(ref: Features, tgt: Features, step: float = COARSE_STEP_DEG) -> RegResult:
    """Map reference -> target. Both must have the same pitch (same level)."""
    if abs(ref.pitch_um - tgt.pitch_um) > 1e-3 * ref.pitch_um:
        raise ValueError("features must share one pixel size")
    f = max(1.0, COARSE_PITCH_UM / ref.pitch_um)
    rc, tc = _down(ref, f), _down(tgt, f)
    cands = _top_distinct(_coarse(rc, tc, step), 3)
    hr, wr = ref.img.shape
    cr = np.array([wr / 2.0, hr / 2.0])
    results = []
    for score_c, flip, theta0, bc in cands:
        # coarse transform is in coarse px of the cropped images; scale to fine px
        A0 = rot_flip(theta0, flip)
        crc = np.array([rc.img.shape[1] / 2.0, rc.img.shape[0] / 2.0])
        fx, fy = ref.img.shape[1] / rc.img.shape[1], ref.img.shape[0] / rc.img.shape[0]
        ft_x, ft_y = tgt.img.shape[1] / tc.img.shape[1], tgt.img.shape[0] / tc.img.shape[0]
        # target-pixel position of the reference centre, in fine pixels
        c_t = (A0 @ crc + bc) * np.array([ft_x, ft_y])
        best = None
        for dth in (-4.0, -2.0, 0.0, 2.0, 4.0):
            th = theta0 + dth
            A = rot_flip(th, flip)
            b = c_t - A @ cr
            b, sc = _refine_shift(ref, tgt, A, b)
            if best is None or sc > best[0]:
                best = (sc, th, b)
        sc, th, b = best
        for dth in (-1.0, -0.5, 0.5, 1.0):
            A = rot_flip(th + dth, flip)
            c_cur = rot_flip(th, flip) @ cr + b
            b2, s2 = _refine_shift(ref, tgt, A, c_cur - A @ cr)
            if s2 > sc:
                sc, th, b = s2, th + dth, b2
        results.append((sc, flip, th, b))
    results.sort(key=lambda r: -r[0])
    sc, flip, th, b = results[0]
    others = [r[0] for r in results[1:]]
    margin = sc - (max(others) if others else 0.0)
    # crop-pixel transform -> full level pixels -> um (edge-based coordinates)
    A = rot_flip(th, flip)
    o_r = np.array(ref.origin_px, float)
    o_t = np.array(tgt.origin_px, float)
    b_full = b + o_t - A @ o_r
    b_full = b_full - (A - np.eye(2)) @ np.array([0.5, 0.5])          # index -> edge coordinates
    P = ref.pitch_um
    conf = float(np.clip((sc - 0.25) / 0.45, 0, 1) * (0.55 + 0.45 * np.clip(margin / 0.12, 0, 1)))
    return RegResult(flip, float((th + 180) % 360 - 180), float(b_full[0] * P), float(b_full[1] * P),
                     float(sc), float(margin), conf)
