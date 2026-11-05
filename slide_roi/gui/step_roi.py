"""Step 4: reference slide preview with ROI drawing."""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from .. import geometry
from ..project import Roi
from .context import Context
from .roi_items import RoiItem
from .viewer import MultiChannelViewer
from .workers import PreviewWorker


class ReferenceStep(QWidget):
    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        self.cache: dict[str, tuple[dict, int]] = {}
        self.workers: dict[str, PreviewWorker] = {}
        self.items: list[RoiItem] = []
        self.um_per_scene_px = 1.0       # um per preview pixel of the slide currently shown
        self.ref_um_per_px = 0.325
        self._syncing = False

        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(self._choose)
        self.status = QLabel("")
        self.viewer = MultiChannelViewer()
        self.viewer.colors_changed.connect(self._colors)
        self.viewer.view.rect_drawn.connect(self._rect_drawn)
        self.viewer.view.scene().selectionChanged.connect(self._selection_changed)

        # ROI panel
        box = QGroupBox("Zoomed ROIs")
        bl = QVBoxLayout(box)
        self.list = QListWidget()
        self.list.setMaximumHeight(90)
        self.list.currentRowChanged.connect(self._list_changed)
        self.count_label = QLabel("")
        self.count_label.setWordWrap(True)
        self.draw_btn = QPushButton("Draw ROI")
        self.draw_btn.clicked.connect(self._start_draw)
        self.del_btn = QPushButton("Delete")
        self.del_btn.clicked.connect(self._delete)
        row = QHBoxLayout()
        row.addWidget(self.draw_btn)
        row.addWidget(self.del_btn)
        self.w_spin = self._spin(10, 20000, 10)
        self.h_spin = self._spin(10, 20000, 10)
        self.rot_spin = self._spin(-180, 180, 1)
        self.lock = QCheckBox("Lock aspect ratio")
        self.lock.setChecked(True)
        self.px_label = QLabel("")
        self.px_label.setWordWrap(True)
        self.hint = QLabel("Draw a rectangle on the image, then drag it to move or drag its corner "
                           "to resize. Width and height are in µm.")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #666;")
        bl.addWidget(self.hint)
        bl.addWidget(self.count_label)
        bl.addWidget(self.list)
        bl.addLayout(row)
        for text, w in (("Width (µm)", self.w_spin), ("Height (µm)", self.h_spin), ("Rotation (°)", self.rot_spin)):
            r = QHBoxLayout()
            r.addWidget(QLabel(text), 1)
            r.addWidget(w, 1)
            bl.addLayout(r)
        bl.addWidget(self.lock)
        bl.addWidget(self.px_label)
        self.viewer.sl.insertWidget(0, box)
        for w in (self.w_spin, self.h_spin, self.rot_spin):
            w.valueChanged.connect(self._fields_changed)
        self.lock.toggled.connect(self._lock_toggled)

        top = QHBoxLayout()
        top.addWidget(QLabel("Reference slide:"))
        top.addWidget(self.combo, 1)
        top.addWidget(self.status)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.viewer, 1)
        ctx.reset.connect(self._on_reset)

    @staticmethod
    def _spin(lo, hi, step):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(0)
        return s

    # -- slide loading ---------------------------------------------------------
    def _on_reset(self):
        self.cache.clear()
        self.items = []

    def _colors(self, colors):
        o = self.ctx.project.options
        o.colors = {k: tuple(v) for k, v in colors.items()}
        o.fixed_limits = self.viewer.current_limits()

    def refresh(self):
        sel = self.ctx.selected_entries()
        cur = self.ctx.project.reference
        self.combo.blockSignals(True)
        self.combo.clear()
        for e in sel:
            self.combo.addItem(e.label, e.key)
        i = self.combo.findData(cur)
        self.combo.setCurrentIndex(i if i >= 0 else 0)
        self.combo.blockSignals(False)
        self.viewer.set_colors(self.ctx.project.options.colors)
        self.viewer.set_limits(self.ctx.project.options.fixed_limits)
        self._update_counts()
        self._choose()

    def _entry(self, key):
        return next(x for x in self.ctx.entries if x.key == key)

    def _choose(self, *_):
        key = self.combo.currentData()
        if key is None:
            self.status.setText("Select at least one slide in step 1.")
            return
        if key != self.ctx.project.reference and self.ctx.project.placements:
            self.ctx.project.placements = {}          # placements are relative to the reference
        self.ctx.project.reference = key
        if key in self.cache:
            self._show(key)
            return
        self.status.setText("Loading preview…")
        w = PreviewWorker(key, self._entry(key).region)
        w.done.connect(self._loaded)
        w.failed.connect(lambda k, m: self.status.setText(f"Couldn't read {k}: {m}"))
        self.workers[key] = w
        w.start()

    def _loaded(self, key, data, level):
        self.cache[key] = (data, level)
        if key == self.combo.currentData():
            self._show(key)

    def _show(self, key):
        data, level = self.cache[key]
        r = self._entry(key).region
        w, h = r.size_um
        self.um_per_scene_px = r.um_per_px * 2 ** level
        self.ref_um_per_px = r.um_per_px
        self.status.setText("")
        self.viewer.show_arrays(data, f"{self._entry(key).label}\n{w / 1000:.2f} × {h / 1000:.2f} mm\n"
                                      f"{r.um_per_px:.4f} µm/px full resolution\npreview: 1/{2 ** level} scale")
        self.ctx.project.options.fixed_limits = self.viewer.current_limits()
        self._rebuild_items()

    # -- ROI items <-> project ----------------------------------------------------
    def _update_counts(self):
        """Keep the 'ROI k of N' wording, the Draw button and the list in step with step 3's count."""
        n, have = self.ctx.project.options.n_rois, len(self.ctx.project.rois)
        if have < n:
            self.draw_btn.setText(f"Draw ROI {have + 1} of {n}")
            self.count_label.setText(f"{have} of {n} ROI(s) drawn.")
        else:
            self.draw_btn.setText("Draw ROI")
            extra = have - n
            self.count_label.setText(f"All {n} ROI(s) drawn." + (
                f" {extra} extra ROI(s) will not be exported. Raise the number in step 3 to use them."
                if extra else ""))
        self.draw_btn.setEnabled(have < n)
        self.draw_btn.setToolTip("" if have < n else "Change the number of ROIs per slide in step 3 to add more.")
        self._syncing = True
        for i in range(self.list.count()):
            self.list.item(i).setText(self.ctx.project.rois[i].name + ("" if i < n else "  (not exported)"))
        self._syncing = False

    def _rebuild_items(self):
        sc = self.viewer.view.scene()
        for it in self.items:
            sc.removeItem(it)
        self.items = []
        s = self.um_per_scene_px
        for i, roi in enumerate(self.ctx.project.rois):
            it = RoiItem(i, roi.cx_um / s, roi.cy_um / s, roi.width_um / s / 2, roi.height_um / s / 2,
                         roi.rotation_deg, self._item_changed)
            it.lock_aspect = roi.lock_aspect
            sc.addItem(it)
            self.items.append(it)
        self._fill_list()

    def _fill_list(self, select: int | None = None):
        self._syncing = True
        self.list.clear()
        for r in self.ctx.project.rois:
            self.list.addItem(r.name)
        if self.ctx.project.rois:
            self.list.setCurrentRow(select if select is not None else 0)
        self._syncing = False
        self._update_counts()
        self._load_fields()

    def _rect_drawn(self, r: QRectF):
        s = self.um_per_scene_px
        n = len(self.ctx.project.rois) + 1
        roi = Roi(f"ROI{n}", r.width() * s, r.height() * s, r.center().x() * s, r.center().y() * s)
        self.ctx.project.rois.append(roi)
        self._rebuild_items()
        self._fill_list(len(self.ctx.project.rois) - 1)
        self._select_item(n - 1)

    def _start_draw(self):
        if len(self.ctx.project.rois) >= self.ctx.project.options.n_rois:
            return
        self.viewer.view.set_draw_mode(True)
        self.status.setText("Drag on the image to draw the ROI…")

    def _delete(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.ctx.project.rois):
            del self.ctx.project.rois[i]
            for k, r in enumerate(self.ctx.project.rois):
                r.name = f"ROI{k + 1}"
            self.ctx.project.placements = {}
            self._rebuild_items()

    def _drop_local(self, roi: Roi):
        """The fine-tuning was computed for the ROI as it was: forget it when the ROI changes."""
        for pl in self.ctx.project.placements.values():
            pl.local.pop(roi.name, None)
            pl.auto_local.pop(roi.name, None)

    def _item_changed(self, it: RoiItem):
        if self._syncing:
            return
        s = self.um_per_scene_px
        roi = self.ctx.project.rois[it.index]
        self._drop_local(roi)
        roi.cx_um, roi.cy_um = it.pos().x() * s, it.pos().y() * s
        roi.width_um, roi.height_um = 2 * it.half_w * s, 2 * it.half_h * s
        roi.rotation_deg = it.rotation()
        if it.index == self.list.currentRow():
            self._load_fields()

    def _select_item(self, i):
        sc = self.viewer.view.scene()
        sc.blockSignals(True)
        sc.clearSelection()
        if 0 <= i < len(self.items):
            self.items[i].setSelected(True)
        sc.blockSignals(False)

    def _selection_changed(self):
        sel = [it for it in self.items if it.isSelected()]
        if sel and sel[0].index != self.list.currentRow():
            self.list.setCurrentRow(sel[0].index)

    def _list_changed(self, i):
        if self._syncing:
            return
        self._select_item(i)
        self._load_fields()

    def _lock_toggled(self, on):
        i = self.list.currentRow()
        if 0 <= i < len(self.ctx.project.rois):
            self.ctx.project.rois[i].lock_aspect = on
            self.items[i].lock_aspect = on

    # -- fields ---------------------------------------------------------------------
    def _load_fields(self):
        i = self.list.currentRow()
        has = 0 <= i < len(self.ctx.project.rois)
        for w in (self.w_spin, self.h_spin, self.rot_spin, self.lock, self.del_btn):
            w.setEnabled(has)
        self._syncing = True
        if has:
            r = self.ctx.project.rois[i]
            self.w_spin.setValue(round(r.width_um))
            self.h_spin.setValue(round(r.height_um))
            self.rot_spin.setValue(round(r.rotation_deg))
            self.lock.setChecked(r.lock_aspect)
            wp, hp = geometry.out_size_px(r.width_um, r.height_um, self.ref_um_per_px)
            self.px_label.setText(f"Output: {wp} × {hp} px at {self.ref_um_per_px:.4f} µm/px, "
                                  "the same size on every slide.")
        else:
            self.px_label.setText("")
        self._syncing = False

    def _fields_changed(self):
        if self._syncing:
            return
        i = self.list.currentRow()
        if not (0 <= i < len(self.ctx.project.rois)):
            return
        r, it, s = self.ctx.project.rois[i], self.items[i], self.um_per_scene_px
        self._drop_local(r)
        w, h = self.w_spin.value(), self.h_spin.value()
        sender = self.sender()
        if self.lock.isChecked() and sender in (self.w_spin, self.h_spin) and r.width_um > 0 and r.height_um > 0:
            ratio = r.width_um / r.height_um
            if sender is self.w_spin:
                h = max(10.0, round(w / ratio))
            else:
                w = max(10.0, round(h * ratio))
        r.width_um, r.height_um, r.rotation_deg = w, h, self.rot_spin.value()
        it._quiet = True
        it.set_half_size(w / s / 2, h / s / 2)
        it.setRotation(r.rotation_deg)
        it._quiet = False
        self._load_fields()
