"""ROI geometry: map output pixels of a (possibly rotated/flipped) ROI to source pixels."""
from __future__ import annotations

import math

import cv2
import numpy as np


def out_size_px(width_um: float, height_um: float, um_per_px: float) -> tuple[int, int]:
    """Output size in pixels at the given resolution (identical for every slide)."""
    return max(1, round(width_um / um_per_px)), max(1, round(height_um / um_per_px))


def roi_matrix(cx_um: float, cy_um: float, width_um: float, height_um: float, rotation_deg: float,
               flip: bool, out_um_per_px: float, src_um_per_px: tuple[float, float]) -> np.ndarray:
    """2x3 matrix mapping output pixel (u, v) to level-0 source pixel (x, y).

    The ROI is centred at (cx, cy) um on the slide and turned by rotation_deg
    (clockwise on screen, as y points down).  flip mirrors the output left to
    right, which is how a slide scanned mirrored is brought back to the
    reference orientation.
    """
    w_px, h_px = out_size_px(width_um, height_um, out_um_per_px)
    t = math.radians(rotation_deg)
    c, s = math.cos(t), math.sin(t)
    fx = -1.0 if flip else 1.0
    # Pixel-centre convention: pixel index u sits at u + 0.5, so flips and quarter turns are exact.
    # output pixel index -> um relative to the ROI centre
    a = np.array([[fx * out_um_per_px, 0, fx * out_um_per_px * (0.5 - w_px / 2)],
                  [0, out_um_per_px, out_um_per_px * (0.5 - h_px / 2)],
                  [0, 0, 1]], float)
    rot = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)
    tr = np.array([[1, 0, cx_um], [0, 1, cy_um], [0, 0, 1]], float)
    # um -> source pixel position, then position -> index (minus half a pixel)
    to_src = np.array([[1 / src_um_per_px[0], 0, -0.5], [0, 1 / src_um_per_px[1], -0.5], [0, 0, 1]], float)
    return (to_src @ tr @ rot @ a)[:2]


def source_bbox(m: np.ndarray, w_px: int, h_px: int, pad: int = 2) -> tuple[int, int, int, int]:
    """Integer bounding box (x0, y0, x1, y1) in source pixels covering the output."""
    corners = np.array([[0, 0, 1], [w_px, 0, 1], [0, h_px, 1], [w_px, h_px, 1]], float)
    pts = corners @ m.T
    x0, y0 = np.floor(pts.min(0)).astype(int) - pad
    x1, y1 = np.ceil(pts.max(0)).astype(int) + pad
    return int(x0), int(y0), int(x1), int(y1)


def extract(region, channel: int, m: np.ndarray, w_px: int, h_px: int, level: int = 0) -> np.ndarray:
    """Warp one channel of `region` into the ROI frame (zeros outside the scan).

    `m` maps to pixels of pyramid level `level` (0 = full resolution)."""
    x0, y0, x1, y1 = source_bbox(m, w_px, h_px)
    cx0, cy0 = max(x0, 0), max(y0, 0)
    lw, lh = region.level_size(level) if level else (region.width, region.height)
    cx1, cy1 = min(x1, lw), min(y1, lh)
    if cx1 <= cx0 or cy1 <= cy0:
        return np.zeros((h_px, w_px), region.ets.dtype)
    src = region.read(level, channel, cx0, cy0, cx1 - cx0, cy1 - cy0)
    m2 = m.copy()
    # the crop starts at (cx0, cy0): shift the source coordinates by that offset
    m2[0, 2] -= cx0
    m2[1, 2] -= cy0
    return cv2.warpAffine(src, m2, (w_px, h_px), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def fraction_inside(region, m: np.ndarray, w_px: int, h_px: int) -> float:
    """Share of the ROI's area that lies within the scanned rectangle (for warnings)."""
    n = 24
    u, v = np.meshgrid(np.linspace(0, w_px, n), np.linspace(0, h_px, n))
    pts = np.stack([u.ravel(), v.ravel(), np.ones(n * n)], 1) @ m.T
    inside = (pts[:, 0] >= 0) & (pts[:, 0] < region.width) & (pts[:, 1] >= 0) & (pts[:, 1] < region.height)
    return float(inside.mean())


def global_pose(roi, pl) -> tuple[float, float, float, bool]:
    """Pose from the slide-wide transform alone (no per-ROI correction)."""
    if pl is None:
        return roi.cx_um, roi.cy_um, roi.rotation_deg, False
    t = math.radians(pl.theta_deg)
    c, s = math.cos(t), math.sin(t)
    x = -roi.cx_um if pl.flip else roi.cx_um
    cx = c * x - s * roi.cy_um + pl.bx_um
    cy = s * x + c * roi.cy_um + pl.by_um
    rot = pl.theta_deg + (-roi.rotation_deg if pl.flip else roi.rotation_deg)
    return cx, cy, (rot + 180.0) % 360.0 - 180.0, pl.flip


def local_of(roi, pl) -> tuple[float, float, float]:
    """(dx_um, dy_um, drot_deg) correction of this ROI on this slide, zeros if none."""
    if pl is None:
        return 0.0, 0.0, 0.0
    v = pl.local.get(roi.name)
    return (float(v[0]), float(v[1]), float(v[2])) if v else (0.0, 0.0, 0.0)


def target_pose(roi, pl) -> tuple[float, float, float, bool]:
    """(cx_um, cy_um, rotation_deg, flip) of a reference ROI on a slide with placement `pl`.

    With p_t = R(theta) F p_r + b the crop axes become R(theta) F R(phi) = R(theta +/- phi) F, so the
    rotation is theta + phi, or theta - phi when mirrored.  pl=None means "same place as the reference".
    The ROI's own local correction (from the refinement step or the editor) is added on top.
    """
    cx, cy, rot, flip = global_pose(roi, pl)
    dx, dy, de = local_of(roi, pl)
    return cx + dx, cy + dy, (rot + de + 180.0) % 360.0 - 180.0, flip


def _centre_after(pl, roi) -> tuple[float, float]:
    cx, cy, _, _ = target_pose(roi, pl)
    return cx, cy


def _keep_centre(pl, roi, centre) -> None:
    """Adjust the translation so that `roi` stays centred at `centre` after theta/flip changed."""
    t = math.radians(pl.theta_deg)
    c, s = math.cos(t), math.sin(t)
    x = -roi.cx_um if pl.flip else roi.cx_um
    dx, dy, _ = local_of(roi, pl)
    pl.bx_um = centre[0] - dx - (c * x - s * roi.cy_um)
    pl.by_um = centre[1] - dy - (s * x + c * roi.cy_um)


def rotate_about(pl, roi, delta_deg: float) -> None:
    """Turn the whole slide placement by delta_deg around the centre of `roi`."""
    centre = _centre_after(pl, roi)
    pl.theta_deg = (pl.theta_deg + delta_deg + 180.0) % 360.0 - 180.0
    _keep_centre(pl, roi, centre)


def set_flip(pl, roi, flip: bool) -> None:
    """Mirror or un-mirror the placement, keeping `roi` where it is."""
    centre = _centre_after(pl, roi)
    pl.flip = flip
    _keep_centre(pl, roi, centre)


def translate(pl, dx_um: float, dy_um: float) -> None:
    pl.bx_um += dx_um
    pl.by_um += dy_um
