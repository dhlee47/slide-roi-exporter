"""Batch export: ROI crops and overviews to TIFF / PNG / JPG, one file per channel plus merge."""
from __future__ import annotations

import dataclasses
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np
import tifffile

from . import geometry
from .project import ExportOptions, Placement, Roi
from .render import auto_limits, merge_rgb, to_8bit
from .sheet import Row, channel_label, filename

EXT = {"tiff": "tif", "png": "png", "jpg": "jpg"}
ROI_COLORS = [(255, 255, 0), (0, 255, 255), (255, 0, 255), (255, 128, 0), (128, 255, 0), (255, 255, 255)]


@dataclass
class Job:
    """Everything needed to export one slide region (read-only)."""
    key: str
    slide_name: str
    region: object            # slide.Region
    row: Row | None
    multi: bool
    placement: Placement | None = None     # transform from the reference slide (None = same position)
    ref_size_um: tuple[float, float] | None = None   # reference slide size: overviews are drawn in its frame


@dataclass
class Result:
    written: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


def default_output_dir(folder: str, opts: ExportOptions) -> str:
    return opts.output_dir or os.path.join(folder, "export")


def planned_files(jobs: list[Job], rois: list[Roi], opts: ExportOptions, sheet, out_dir: str,
                  channels: list[str] | None = None) -> list[str]:
    """Every file the export would create (for the summary and overwrite check)."""
    ext = EXT[opts.fmt]
    out = []
    for j in jobs:
        names = [c for c in j.region.channel_names if not channels or c in channels]
        kinds = [channel_label(c, j.row, sheet) for c in names] + (["Merge"] if opts.merge else [])
        reg = j.region.index if j.multi else None
        for i in range(len(rois)):
            for k in kinds:
                out.append(os.path.join(out_dir, filename(j.slide_name, j.row, k, ext, roi=i + 1, region=reg)))
        if opts.overview:
            for k in kinds:
                out.append(os.path.join(out_dir, filename(j.slide_name, j.row, k, ext, region=reg)))
    return out


# -- writing --------------------------------------------------------------------------------

def _write(path: str, img: np.ndarray, fmt: str, um_per_px: float) -> None:
    """Write one image. cv2.imwrite can't take non-ASCII Windows paths, so encode in memory."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    if fmt == "tiff":
        res = 1e4 / um_per_px                         # pixels per centimetre
        tifffile.imwrite(tmp, img, photometric="rgb" if img.ndim == 3 else "minisblack",
                         compression="zlib", resolution=(res, res), resolutionunit="CENTIMETER",
                         metadata=None)
    else:
        arr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR) if img.ndim == 3 else img
        ext = ".png" if fmt == "png" else ".jpg"
        params = [cv2.IMWRITE_JPEG_QUALITY, 95] if fmt == "jpg" else [cv2.IMWRITE_PNG_COMPRESSION, 3]
        ok, buf = cv2.imencode(ext, arr, params)
        if not ok:
            raise IOError(f"could not encode {path}")
        with open(tmp, "wb") as f:
            f.write(buf.tobytes())
    os.replace(tmp, path)


def _channel_image(a: np.ndarray, lo_hi: tuple[float, float], opts: ExportOptions) -> np.ndarray:
    """What gets saved for a single channel: raw 16-bit or contrast-scaled 8-bit."""
    if opts.fmt == "jpg" or opts.bit_depth == 8:
        return to_8bit(a, *lo_hi)
    return a


def _limits(name: str, a: np.ndarray, opts: ExportOptions) -> tuple[float, float]:
    if opts.contrast == "fixed" and name in opts.fixed_limits:
        return tuple(opts.fixed_limits[name])
    return auto_limits(a, tuple(opts.auto_percentiles))


# -- one slide ------------------------------------------------------------------------------

def _export_slide(job: Job, rois: list[Roi], opts: ExportOptions, sheet, out_dir: str,
                  ref_um_per_px: float, channels: list[str] | None, existing: str,
                  cancel: threading.Event, on_file: Callable[[str, str], None]) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []
    region = dataclasses.replace(job.region, _ets=None)          # private file handle per thread
    ext = EXT[opts.fmt]
    names = [c for c in region.channel_names if not channels or c in channels]
    idx = {n: region.channel_names.index(n) for n in names}
    reg = job.region.index if job.multi else None

    def target(kind: str, roi: int | None) -> str:
        return os.path.join(out_dir, filename(job.slide_name, job.row, kind, ext, roi=roi, region=reg))

    def emit(path: str, img: np.ndarray, kind_done: str):
        if os.path.exists(path) and existing == "skip":
            on_file(path, "skipped")
            return
        _write(path, img, opts.fmt, ref_um_per_px)
        on_file(path, "written")

    try:
        # ROI crops
        for i, roi in enumerate(rois):
            if cancel.is_set():
                return errors
            cx, cy, rot, flip = geometry.target_pose(roi, job.placement)
            w_px, h_px = geometry.out_size_px(roi.width_um, roi.height_um, ref_um_per_px)
            m = geometry.roi_matrix(cx, cy, roi.width_um, roi.height_um, rot, flip, ref_um_per_px,
                                    region.pixel_size_um)
            crops = {n: geometry.extract(region, idx[n], m, w_px, h_px) for n in names}
            lims = {n: _limits(n, a, opts) for n, a in crops.items()}
            for n, a in crops.items():
                emit(target(channel_label(n, job.row, sheet), i + 1), _channel_image(a, lims[n], opts), "roi")
            if opts.merge and crops:
                rgb = merge_rgb(crops, lims, opts.colors)
                emit(target("Merge", i + 1), rgb, "roi")
        # overview
        if opts.overview and not cancel.is_set():
            ov = _overview(region, idx, opts, rois, job, ref_um_per_px)
            lims = {n: _limits(n, a, opts) for n, a in ov.items()}
            for n, a in ov.items():
                emit(target(channel_label(n, job.row, sheet), None), _channel_image(a, lims[n], opts), "ov")
            if opts.merge and ov:
                rgb = merge_rgb(ov, lims, opts.colors)
                rgb = _draw_rois(rgb, region, rois, job, ref_um_per_px, opts)
                emit(target("Merge", None), rgb, "ov")
    except Exception as e:
        errors.append((job.key, f"{type(e).__name__}: {e}"))
    finally:
        if region._ets is not None:
            region._ets.close()
    return errors


def _aligned(job: Job) -> bool:
    return job.placement is not None and job.ref_size_um is not None


def _ref_frame(job: Job, target_w: int):
    """Overview canvas in the reference slide's frame: (pitch um/px, w_px, h_px, pose of the canvas on this slide)."""
    W, H = job.ref_size_um
    pitch = W / target_w
    w_px, h_px = geometry.out_size_px(W, H, pitch)
    cx, cy, rot, flip = geometry.global_pose(Roi("ref", W, H, W / 2, H / 2, 0.0), job.placement)
    return pitch, w_px, h_px, (cx, cy, rot, flip)


def _overview_aligned(region, idx, opts, job) -> dict[str, np.ndarray]:
    """The whole slide turned (and mirrored) into the reference's orientation, using the registration."""
    pitch, w_px, h_px, (cx, cy, rot, flip) = _ref_frame(job, opts.overview_width_px)
    W, H = job.ref_size_um
    ps = region.um_per_px
    level = int(min(max(np.floor(np.log2(max(pitch / ps, 1.0))), 0), region.n_levels - 1))
    src = ps * 2 ** level
    m = geometry.roi_matrix(cx, cy, W, H, rot, flip, pitch, (src, src))
    return {n: geometry.extract(region, c, m, w_px, h_px, level=level) for n, c in idx.items()}


def _overview(region, idx: dict[str, int], opts: ExportOptions, rois, job, ref_um_per_px) -> dict[str, np.ndarray]:
    if _aligned(job):
        return _overview_aligned(region, idx, opts, job)
    target_w = opts.overview_width_px
    level = 0
    for lvl in range(region.n_levels):            # coarsest level that is still at least target_w wide
        if region.level_size(lvl)[0] >= target_w:
            level = lvl
    w, h = region.level_size(level)
    out_h = max(1, round(target_w * region.height / region.width))
    res = {}
    for n, c in idx.items():
        a = region.read(level, c, 0, 0, w, h)
        res[n] = cv2.resize(a, (target_w, out_h), interpolation=cv2.INTER_AREA)
    return res


def _draw_rois(rgb: np.ndarray, region, rois: list[Roi], job: Job, ref_um_per_px: float,
               opts: ExportOptions) -> np.ndarray:
    """Burn the ROI outlines into the (merge) overview."""
    out = np.ascontiguousarray(rgb.copy())
    scale = out.shape[1] / region.width            # overview px per source px
    aligned = _aligned(job)
    if aligned:
        pitch = job.ref_size_um[0] / out.shape[1]
        th = math.radians(job.placement.theta_deg)
        co, si = math.cos(th), math.sin(th)
        fx = -1.0 if job.placement.flip else 1.0
    thick = max(2, out.shape[1] // 600)
    for i, roi in enumerate(rois):
        cx, cy, rot, flip = geometry.target_pose(roi, job.placement)
        w_px, h_px = geometry.out_size_px(roi.width_um, roi.height_um, ref_um_per_px)
        m = geometry.roi_matrix(cx, cy, roi.width_um, roi.height_um, rot, flip, ref_um_per_px,
                                region.pixel_size_um)
        pts = np.array([[0, 0, 1], [w_px, 0, 1], [w_px, h_px, 1], [0, h_px, 1]], float) @ m.T
        if aligned:          # slide pixels -> um -> reference um (inverse registration) -> overview pixels
            q = pts * np.array(region.pixel_size_um) - [job.placement.bx_um, job.placement.by_um]
            r = np.stack([co * q[:, 0] + si * q[:, 1], -si * q[:, 0] + co * q[:, 1]], 1)
            pts = np.stack([fx * r[:, 0], r[:, 1]], 1) / pitch
        else:
            pts = pts * scale
        cv2.polylines(out, [np.round(pts).astype(np.int32).reshape(-1, 1, 2)], True,
                      ROI_COLORS[i % len(ROI_COLORS)], thick, cv2.LINE_AA)
        cv2.putText(out, str(i + 1), tuple(np.round(pts[0]).astype(int) + [thick * 2, -thick * 2]),
                    cv2.FONT_HERSHEY_SIMPLEX, max(0.6, out.shape[1] / 2500), ROI_COLORS[i % len(ROI_COLORS)],
                    thick, cv2.LINE_AA)
    return out


# -- batch ----------------------------------------------------------------------------------

def export_all(jobs: list[Job], rois: list[Roi], opts: ExportOptions, sheet, out_dir: str,
               ref_um_per_px: float, *, channels: list[str] | None = None, existing: str = "overwrite",
               workers: int = 4, cancel: threading.Event | None = None,
               progress: Callable[[int, int, str], None] | None = None) -> Result:
    """Export every job. progress(done_files, total_files, last_path) is called from worker threads."""
    cancel = cancel or threading.Event()
    result = Result()
    total = len(planned_files(jobs, rois, opts, sheet, out_dir, channels))
    lock = threading.Lock()

    def on_file(path: str, status: str):
        with lock:
            (result.written if status == "written" else result.skipped).append(path)
            if progress:
                progress(len(result.written) + len(result.skipped), total, path)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(_export_slide, j, rois, opts, sheet, out_dir, ref_um_per_px, channels, existing,
                            cancel, on_file) for j in jobs]
        for f in as_completed(futs):
            result.errors += f.result()
    result.cancelled = cancel.is_set()
    return result
