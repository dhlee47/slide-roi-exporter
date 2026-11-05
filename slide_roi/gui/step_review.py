"""Step 5: automatic placement of the ROIs on every slide, review and manual correction."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
                               QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

from .. import geometry
from ..project import Placement
from .context import Context
from .placement_worker import PlacementWorker
from .roi_items import COLORS, RoiItem
from .viewer import MultiChannelViewer
from .workers import PreviewWorker

REVIEW_THRESHOLD = 0.85
ICON_W, ICON_H = 250, 180


def _gray_image(g: np.ndarray) -> QImage:
    g = np.ascontiguousarray(g)
    h, w = g.shape
    return QImage(g.data, w, h, w, QImage.Format_Grayscale8).copy()


def roi_corners(roi, pl, scale_um: float) -> list[QPointF]:
    """Corners of a ROI on a slide, in thumbnail pixels (scale_um = um per pixel)."""
    cx, cy, rot, _ = geometry.target_pose(roi, pl)
    t = math.radians(rot)
    c, s = math.cos(t), math.sin(t)
    pts = []
    for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        x, y = dx * roi.width_um / 2, dy * roi.height_um / 2
        pts.append(QPointF((cx + c * x - s * y) / scale_um, (cy + s * x + c * y) / scale_um))
    return pts


WEAK_UNTUNED = 0.15      # fine-tune found nothing and the pattern at the global position matches this poorly
WEAK_TUNED = 0.50        # fine-tune moved the ROI but the result still matches this poorly


def weak_rois(pl: Placement | None) -> list[str]:
    """ROIs whose cell pattern does not clearly agree with the reference (from the automatic fine-tune)."""
    out = []
    for name, v in (pl.auto_local if pl else {}).items():
        if len(v) < 5:
            continue
        moved = math.hypot(v[0], v[1]) > 0 or v[2] != 0
        if (moved and v[4] < WEAK_TUNED) or (not moved and v[3] < WEAK_UNTUNED):
            out.append(name)
    return out


def needs_review(pl: Placement | None) -> bool:
    if pl is None:
        return True
    return not pl.accepted and ((pl.confidence or 0.0) < REVIEW_THRESHOLD or bool(weak_rois(pl)))


class ReviewStep(QWidget):
    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        self.thumbs: dict[str, tuple[np.ndarray, float]] = {}
        self.worker: PlacementWorker | None = None
        self.run_btn = QPushButton("Run automatic placement")
        self.run_btn.clicked.connect(self.run)
        self.local_check = QCheckBox("Fine-tune each ROI")
        self.local_check.setChecked(True)
        self.local_check.setToolTip("After the whole-section match, nudge each ROI by comparing the cell pattern "
                                    "around it.")
        self.refine_btn = QPushButton("Re-tune ROIs")
        self.refine_btn.setToolTip("Redo only the fine-tuning of each ROI, keeping the whole-section matches.")
        self.refine_btn.clicked.connect(lambda: self.run(local_only=True))
        self.accept_btn = QPushButton("Accept all")
        self.accept_btn.clicked.connect(self._accept_all)
        self.filter = QComboBox()
        self.filter.addItems(["All slides", "Needs review"])
        self.filter.currentIndexChanged.connect(self._apply_filter)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.list = QListWidget()
        self.list.setViewMode(QListView.IconMode)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setMovement(QListView.Static)
        self.list.setIconSize(QSize(ICON_W, ICON_H))
        self.list.setGridSize(QSize(ICON_W + 24, ICON_H + 44))
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemDoubleClicked.connect(self._open_editor)
        self.hint = QLabel("Double-click a slide to move or rotate its ROIs. Amber or red means check it.")
        self.hint.setStyleSheet("color: #666;")
        top = QHBoxLayout()
        top.addWidget(self.run_btn)
        top.addWidget(self.local_check)
        top.addWidget(self.refine_btn)
        top.addWidget(self.accept_btn)
        top.addWidget(QLabel("Show:"))
        top.addWidget(self.filter)
        top.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.bar)
        lay.addWidget(self.info)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.hint)
        ctx.reset.connect(self._on_reset)

    def _on_reset(self):
        self.thumbs.clear()
        self.list.clear()

    # -- list ------------------------------------------------------------------------
    def refresh(self):
        c = self.ctx
        sel = c.selected_entries()
        if sel and c.project.reference not in [e.key for e in sel]:
            c.project.reference = sel[0].key
        ref = c.project.reference
        self.list.clear()
        for e in sel:
            it = QListWidgetItem(e.label)
            it.setData(Qt.UserRole, e.key)
            self.list.addItem(it)
            self._update_item(it)
        refe = next((e for e in sel if e.key == ref), None)
        n = len(c.project.rois)
        msg = f"Reference: {refe.label if refe else '-'}, {n} ROI(s). "
        if n == 0:
            msg += "Draw ROIs in step 4 first."
        elif not c.project.placements and len(sel) > 1:
            msg += "Press Run automatic placement to match the other slides."
        self.info.setText(msg)
        idle = not (self.worker and self.worker.isRunning())
        self.run_btn.setEnabled(len(sel) > 1 and idle)
        self.refine_btn.setEnabled(len(sel) > 1 and idle and bool(c.project.placements) and n > 0)
        self._apply_filter()

    def _entry(self, key):
        return next(e for e in self.ctx.entries if e.key == key)

    def _update_item(self, it: QListWidgetItem):
        key = it.data(Qt.UserRole)
        pl = self.ctx.project.placements.get(key)
        is_ref = key == self.ctx.project.reference
        th = self.thumbs.get(key)
        pm = QPixmap(ICON_W, ICON_H)
        pm.fill(QColor(25, 25, 25))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if th is not None and (is_ref or pl is not None):
            g, scale = th
            img = _gray_image(g)
            k = min(ICON_W / img.width(), ICON_H / img.height())
            p.scale(k, k)
            p.drawImage(0, 0, img)
            for i, roi in enumerate(self.ctx.project.rois):
                pts = roi_corners(roi, None if is_ref else pl, scale)
                p.setPen(QPen(COLORS[i % len(COLORS)], 2 / k))
                p.drawPolygon(QPolygonF(pts))
                # a tick from the middle of the top edge shows which way is up
                top = QPointF((pts[0].x() + pts[1].x()) / 2, (pts[0].y() + pts[1].y()) / 2)
                bot = QPointF((pts[2].x() + pts[3].x()) / 2, (pts[2].y() + pts[3].y()) / 2)
                p.drawLine(top, QPointF(top.x() * 0.7 + bot.x() * 0.3, top.y() * 0.7 + bot.y() * 0.3))
        p.end()
        it.setIcon(pm)
        label = self._entry(key).label
        if is_ref:
            it.setText(f"{label} (reference)")
            it.setForeground(QColor(120, 120, 120))
        elif pl is None:
            it.setText(f"{label}: not placed")
            it.setForeground(QColor(190, 40, 40))
        else:
            tag = "checked" if pl.accepted else f"{(pl.confidence or 0) * 100:.0f}%"
            moved = max((math.hypot(v[0], v[1]) for v in pl.local.values()), default=0.0)
            fine = f"  tuned {moved:.0f} µm" if moved >= 20 else ""
            weak = weak_rois(pl)
            warn = f"  ROI match weak ({', '.join(weak)})" if weak and not pl.accepted else ""
            it.setText(f"{label}  {tag}{'  mirrored' if pl.flip else ''}{fine}{warn}")
            it.setToolTip("The cell pattern around this ROI does not clearly match the reference. "
                          "Double-click to check or move it." if warn else "")
            ok = not needs_review(pl)
            it.setForeground(QColor(40, 140, 60) if ok else QColor(190, 120, 0))

    def _apply_filter(self):
        only = self.filter.currentIndex() == 1
        for i in range(self.list.count()):
            it = self.list.item(i)
            key = it.data(Qt.UserRole)
            hide = only and (key == self.ctx.project.reference or not needs_review(self.ctx.project.placements.get(key)))
            it.setHidden(hide)

    def _accept_all(self):
        for pl in self.ctx.project.placements.values():
            pl.accepted = True
        self.refresh()

    # -- run -------------------------------------------------------------------------
    def run(self, local_only: bool = False):
        c = self.ctx
        sel = c.selected_entries()
        ref = next((e for e in sel if e.key == c.project.reference), None)
        if ref is None or len(sel) < 2:
            return
        targets = [(e.key, e.region) for e in sel if e.key != ref.key]
        self.bar.setVisible(True)
        self.bar.setMaximum(len(targets))
        self.bar.setValue(0)
        self.run_btn.setEnabled(False)
        self.refine_btn.setEnabled(False)
        rois = c.project.rois if (self.local_check.isChecked() or local_only) else []
        if local_only:
            targets = [t for t in targets if t[0] in c.project.placements]
            self.bar.setMaximum(max(1, len(targets)))
            self.worker = PlacementWorker(ref.key, ref.region, targets, rois, c.project.placements, mode="local")
        else:
            c.project.placements = {}
            self.worker = PlacementWorker(ref.key, ref.region, targets, rois)
        self.worker.refined.connect(self._refined)
        self.worker.placed.connect(self._placed)
        self.worker.progress.connect(lambda d, t: self.bar.setValue(d))
        self.worker.failed.connect(lambda k, m: self.info.setText(f"Could not place {k}: {m}"))
        self.worker.finished.connect(self._done)
        self.worker.start()

    def _placed(self, key, pl, thumb, scale):
        self.thumbs[key] = (thumb, scale)
        if pl is not None:
            self.ctx.project.placements[key] = pl
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) == key:
                self._update_item(it)
        self._apply_filter()

    def _refined(self, key, local):
        pl = self.ctx.project.placements.get(key)
        if pl is None:
            return
        pl.local = local
        pl.auto_local = {k: list(v) for k, v in local.items()}
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) == key:
                self._update_item(it)

    def _done(self):
        self.bar.setVisible(False)
        self.run_btn.setEnabled(True)
        self.refine_btn.setEnabled(bool(self.ctx.project.placements) and bool(self.ctx.project.rois))
        n = sum(needs_review(p) for p in self.ctx.project.placements.values())
        self.info.setText(f"Placed {len(self.ctx.project.placements)} slide(s). {n} need a check.")
        self.ctx.autosave()

    # -- editing -------------------------------------------------------------------------
    def _open_editor(self, it: QListWidgetItem):
        key = it.data(Qt.UserRole)
        if key == self.ctx.project.reference:
            return
        pl = self.ctx.project.placements.get(key)
        if pl is None:
            pl = self.ctx.project.placements[key] = Placement()
        SlideEditor(self.ctx, self._entry(key), pl, self).exec()
        self._update_item(it)
        self._apply_filter()


class SlideEditor(QDialog):
    """Full preview of one slide with its ROIs; drag to move all of them, spin to rotate."""

    def __init__(self, ctx: Context, entry, pl: Placement, parent=None):
        super().__init__(parent)
        self.ctx, self.entry, self.pl = ctx, entry, pl
        self.setWindowTitle(f"Place ROIs on {entry.label}")
        self.resize(1100, 720)
        self.scale_um = entry.region.um_per_px
        self.items: list[RoiItem] = []
        self._syncing = False
        self.viewer = MultiChannelViewer()
        self.viewer.set_colors(ctx.project.options.colors)
        self.viewer.set_limits(ctx.project.options.fixed_limits)
        self.roi_combo = QComboBox()
        for r in ctx.project.rois:
            self.roi_combo.addItem(r.name)
        self.roi_combo.currentIndexChanged.connect(self._load_fields)
        self.rot = QDoubleSpinBox()
        self.rot.setRange(-180, 180)
        self.rot.setDecimals(1)
        self.rot.setSingleStep(1.0)
        self.rot.editingFinished.connect(self._rot_edited)
        self.together = QCheckBox("Move all ROIs together")
        self.together.setChecked(True)
        self.together.setToolTip("On: dragging or rotating moves every ROI on this slide. "
                                 "Off: only the selected ROI moves (a fine adjustment of that ROI).")
        self.together.toggled.connect(lambda *_: self._status())
        self.flip = QCheckBox("Mirrored (slide is flipped compared with the reference)")
        self.flip.toggled.connect(self._flip_toggled)
        self.status = QLabel("")
        ok = QPushButton("Mark as checked")
        ok.clicked.connect(self._accept)
        reset = QPushButton("Reset to automatic")
        reset.clicked.connect(self._reset)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Rotate ROI:"))
        bar.addWidget(self.roi_combo)
        bar.addWidget(self.rot)
        bar.addWidget(QLabel("degrees"))
        bar.addWidget(self.together)
        bar.addWidget(self.flip)
        bar.addStretch(1)
        bar.addWidget(reset)
        bar.addWidget(ok)
        bar.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.viewer, 1)
        lay.addWidget(self.status)
        lay.addLayout(bar)
        self.worker = PreviewWorker(entry.key, entry.region)
        self.worker.done.connect(self._loaded)
        self.status.setText("Loading preview…")
        self.worker.start()

    def done(self, r):
        if self.worker.isRunning():
            self.worker.wait(5000)
        super().done(r)

    def _loaded(self, key, data, level):
        self.scale_um = self.entry.region.um_per_px * 2 ** level
        self.viewer.show_arrays(data, "")
        self._build_items()
        self._load_fields()

    def _build_items(self):
        sc = self.viewer.view.scene()
        for it in self.items:
            sc.removeItem(it)
        self.items = []
        s = self.scale_um
        for i, roi in enumerate(self.ctx.project.rois):
            cx, cy, rot, _ = geometry.target_pose(roi, self.pl)
            it = RoiItem(i, cx / s, cy / s, roi.width_um / s / 2, roi.height_um / s / 2, rot, self._moved)
            it.handle.setVisible(False)
            sc.addItem(it)
            self.items.append(it)

    def _sync_items(self):
        s = self.scale_um
        self._syncing = True
        for it, roi in zip(self.items, self.ctx.project.rois):
            cx, cy, rot, _ = geometry.target_pose(roi, self.pl)
            it._quiet = True
            it.setPos(cx / s, cy / s)
            it.setRotation(rot)
            it._quiet = False
        self._syncing = False

    def _moved(self, it: RoiItem):
        if self._syncing:
            return
        roi = self.ctx.project.rois[it.index]
        s = self.scale_um
        if self.together.isChecked():
            cx, cy, _, _ = geometry.target_pose(roi, self.pl)
            geometry.translate(self.pl, it.pos().x() * s - cx, it.pos().y() * s - cy)
        else:
            cx, cy, _, _ = geometry.global_pose(roi, self.pl)
            self._set_local(roi, dx=it.pos().x() * s - cx, dy=it.pos().y() * s - cy)
        self.pl.accepted = False
        self._sync_items()
        self._status()

    def _set_local(self, roi, dx=None, dy=None, drot=None):
        old = list(self.pl.local.get(roi.name, [0.0, 0.0, 0.0, 0.0, 0.0]))
        for i, v in enumerate((dx, dy, drot)):
            if v is not None:
                old[i] = float(v)
        self.pl.local[roi.name] = old

    def _cur(self):
        rois = self.ctx.project.rois
        return rois[max(0, self.roi_combo.currentIndex())] if rois else None

    def _load_fields(self):
        roi = self._cur()
        if roi is None:
            return
        self._syncing = True
        self.rot.setValue(geometry.target_pose(roi, self.pl)[2])
        self.flip.setChecked(self.pl.flip)
        self._syncing = False
        self._status()

    def _rot_edited(self):
        roi = self._cur()
        if roi is None or self._syncing:
            return
        cur = geometry.target_pose(roi, self.pl)[2]
        delta = (self.rot.value() - cur + 180.0) % 360.0 - 180.0
        if abs(delta) > 1e-9:
            if self.together.isChecked():
                geometry.rotate_about(self.pl, roi, delta)
            else:
                self._set_local(roi, drot=geometry.local_of(roi, self.pl)[2] + delta)
            self.pl.accepted = False
            self._sync_items()
            self._load_fields()

    def _flip_toggled(self, on):
        roi = self._cur()
        if roi is None or self._syncing or on == self.pl.flip:
            return
        geometry.set_flip(self.pl, roi, on)
        self.pl.accepted = False
        self._sync_items()
        self._load_fields()

    def _status(self):
        conf = self.pl.confidence
        head = f"Automatic confidence: {conf * 100:.0f}%. " if conf is not None else "Placed by hand. "
        roi = self._cur()
        fine = ""
        if roi is not None:
            dx, dy, de = geometry.local_of(roi, self.pl)
            if math.hypot(dx, dy) >= 1 or abs(de) >= 0.1:
                fine = f"{roi.name} fine-tuned by {math.hypot(dx, dy):.0f} µm and {de:+.1f}°. "
        self.status.setText(head + fine + ("Marked as checked." if self.pl.accepted else "Not checked yet."))

    def _accept(self):
        self.pl.accepted = True
        self._status()

    def _reset(self):
        a = self.pl.auto
        if a:
            self.pl.flip, self.pl.theta_deg = a["flip"], a["theta_deg"]
            self.pl.bx_um, self.pl.by_um = a["bx_um"], a["by_um"]
            self.pl.local = {k: list(v) for k, v in self.pl.auto_local.items()}
        else:
            self.pl.local = {}
            self.pl.flip, self.pl.theta_deg, self.pl.bx_um, self.pl.by_um = False, 0.0, 0.0, 0.0
        self.pl.accepted = False
        self._sync_items()
        self._load_fields()
