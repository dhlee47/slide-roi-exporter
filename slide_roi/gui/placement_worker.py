"""Background registration of every target slide against the reference."""
from __future__ import annotations

import dataclasses

import numpy as np
from PySide6.QtCore import QThread, Signal

from .. import geometry, refine
from ..project import Placement
from ..registration import make_features, register, registration_channel
from ..render import auto_limits, normalize
from ..slide import Region


def gray_thumb(region: Region, channel: int, max_dim: int = 520):
    """8-bit grey overview of one channel and its micrometres per pixel."""
    lvl = region.level_for_max_dim(max_dim)
    w, h = region.level_size(lvl)
    a = region.read(lvl, channel, 0, 0, w, h)
    lo, hi = auto_limits(a)
    g = (normalize(a, lo, hi) ** 0.6 * 255).astype(np.uint8)
    return g, region.um_per_px * 2 ** lvl


def refine_slide(ref_crops: dict, region: Region, channel: int, rois: list, pl: Placement) -> dict:
    """Per-ROI local corrections for one slide, keyed by ROI name."""
    reader = refine.RegionReader(region, channel)
    out = {}
    for roi in rois:
        ww, hh = refine.window_um(roi)
        pose = geometry.global_pose(roi, pl)
        out[roi.name] = refine.refine_roi(ref_crops[roi.name], reader, pose, ww, hh).as_list()
    return out


class PlacementWorker(QThread):
    """Registers every target slide against the reference, then refines each ROI locally.

    mode "full": global registration (and thumbnails) for every target, then local refinement.
    mode "local": keep the existing global placements and only redo the per-ROI refinement.
    """
    progress = Signal(int, int)
    placed = Signal(str, object, object, float)    # key, Placement or None, thumbnail array, um per thumb px
    refined = Signal(str, object)                  # key, {roi name: [dx, dy, drot, before, after]}
    failed = Signal(str, str)

    def __init__(self, ref_key: str, ref_region: Region, targets: list[tuple[str, Region]],
                 rois: list | None = None, existing: dict | None = None, mode: str = "full"):
        super().__init__()
        self.ref = (ref_key, dataclasses.replace(ref_region, _ets=None))
        self.targets = [(k, dataclasses.replace(r, _ets=None)) for k, r in targets]
        self.rois = [dataclasses.replace(r) for r in (rois or [])]
        self.existing = {k: dataclasses.replace(p, local={}, auto_local={}, auto=dict(p.auto))
                         for k, p in (existing or {}).items()}
        self.mode = mode
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            key, reg = self.ref
            ch = registration_channel(reg)
            ref_f = make_features(reg, ch) if self.mode == "full" else None
            ref_crops = {}
            if self.rois:
                rr = refine.RegionReader(reg, ch)
                for roi in self.rois:
                    ww, hh = refine.window_um(roi)
                    ref_crops[roi.name] = rr.crop(roi.cx_um, roi.cy_um, roi.rotation_deg, False, ww, hh)
            g, s = gray_thumb(reg, ch)
            self.placed.emit(key, None, g, s)
            reg.ets.close()
        except Exception as e:
            self.failed.emit(self.ref[0], f"reference: {e}")
            return
        total = len(self.targets)
        for i, (key, region) in enumerate(self.targets):
            if self._stop:
                return
            try:
                ch = registration_channel(region)
                if self.mode == "full":
                    res = register(ref_f, make_features(region, ch))
                    auto = dict(flip=res.flip, theta_deg=res.theta_deg, bx_um=res.bx_um, by_um=res.by_um)
                    pl = Placement(res.flip, res.theta_deg, res.bx_um, res.by_um, res.confidence, False, auto)
                    if self.rois:
                        pl.local = refine_slide(ref_crops, region, ch, self.rois, pl)
                        pl.auto_local = {k: list(v) for k, v in pl.local.items()}
                    g, s = gray_thumb(region, ch)
                    self.placed.emit(key, pl, g, s)
                elif key in self.existing and self.rois:
                    self.refined.emit(key, refine_slide(ref_crops, region, ch, self.rois, self.existing[key]))
                    g, s = gray_thumb(region, ch)
                    self.placed.emit(key, None, g, s)
                region.ets.close()
            except Exception as e:
                self.failed.emit(key, str(e))
            self.progress.emit(i + 1, total)
