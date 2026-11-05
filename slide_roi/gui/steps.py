"""The wizard pages: folder, study sheet, export options, reference view."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QRadioButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..project import Project
from ..sheet import channel_label, filename
from .context import Context, Entry
from .workers import ScanWorker

GREEN, AMBER, RED = QColor(40, 140, 60), QColor(190, 120, 0), QColor(190, 40, 40)


def _item(text, checkable=False, checked=False):
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if checkable:
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
    return it


class FolderStep(QWidget):
    """Step 1: choose the folder, tick the slides to export."""
    folder_chosen = Signal(str)

    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        self.worker: ScanWorker | None = None
        self._loading = False
        self.path_label = QLabel("No folder chosen")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        browse = QPushButton("Choose folder…")
        browse.clicked.connect(self.browse)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter slides")
        self.filter.textChanged.connect(self._apply_filter)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Slide", "Size (mm)", "Channels", "Study sheet"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 30)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(4, 160)
        self.table.itemChanged.connect(self._on_item)
        self.summary = QLabel("")
        top = QHBoxLayout()
        top.addWidget(browse)
        top.addWidget(self.path_label, 1)
        btns = QHBoxLayout()
        for text, fn in (("Select all", self.select_all), ("Select none", self.select_none),
                         ("Invert", self.invert)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            btns.addWidget(b)
        btns.addWidget(self.filter, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.progress)
        lay.addLayout(btns)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.summary)
        ctx.entries_added.connect(self._add_rows)
        ctx.reset.connect(self._clear)
        ctx.changed.connect(self._refresh_match)

    # -- folder ----------------------------------------------------------
    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose the folder with the slide scans",
                                             self.ctx.project.folder or "")
        if d:
            self.open_folder(d)

    def open_folder(self, folder: str, keep_project: bool = False):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
        folder = os.path.normpath(folder)
        if not keep_project:
            if not self.ctx.load_autosave(folder):
                self.ctx.project = Project()
        self.ctx.project.folder = folder
        self.path_label.setText(folder)
        self._restore = list(self.ctx.project.selected)
        self.ctx.clear_slides()
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.worker = ScanWorker(folder)
        self.worker.slide_ready.connect(self.ctx.add_slide)
        self.worker.progress.connect(self._progress)
        self.worker.slide_failed.connect(lambda n, m: self.summary.setText(f"Skipped {n}: {m}"))
        self.worker.finished.connect(self._scan_done)
        self.worker.start()
        self.folder_chosen.emit(folder)

    def _progress(self, done, total):
        self.progress.setMaximum(total)
        self.progress.setValue(done)

    def _scan_done(self):
        self.progress.setVisible(False)
        if self.ctx.project.csv_path and self.ctx.sheet is None and os.path.exists(self.ctx.project.csv_path):
            self.ctx.load_sheet_file(self.ctx.project.csv_path)
        else:
            self.ctx.rematch()
        if not self.ctx.entries:
            self.summary.setText("No Olympus .vsi scans with pixel data were found in this folder.")

    # -- table -----------------------------------------------------------
    def _clear(self):
        self._loading = True
        self.table.setRowCount(0)
        self._loading = False

    def _add_rows(self, entries: list[Entry]):
        self._loading = True
        restore = set(getattr(self, "_restore", []))
        for e in entries:
            r = self.table.rowCount()
            self.table.insertRow(r)
            w, h = e.region.size_um
            on = (e.key in restore) if restore else True
            self.table.setItem(r, 0, _item("", True, on))
            self.table.setItem(r, 1, _item(e.label))
            self.table.setItem(r, 2, _item(f"{w / 1000:.1f} × {h / 1000:.1f}"))
            self.table.setItem(r, 3, _item(", ".join(e.region.channel_names)))
            self.table.setItem(r, 4, _item(""))
            self.table.item(r, 1).setData(Qt.UserRole, e.key)
        self._loading = False
        self._collect()

    def _on_item(self, it):
        if not self._loading and it.column() == 0:
            self._collect()

    def _collect(self):
        keys = [self.table.item(r, 1).data(Qt.UserRole) for r in range(self.table.rowCount())
                if self.table.item(r, 0).checkState() == Qt.Checked]
        self.ctx.set_selected(keys)
        self.summary.setText(f"{len(keys)} of {self.table.rowCount()} slides selected")

    def _set_all(self, fn):
        self._loading = True
        for r in range(self.table.rowCount()):
            if not self.table.isRowHidden(r):
                it = self.table.item(r, 0)
                it.setCheckState(Qt.Checked if fn(it.checkState() == Qt.Checked) else Qt.Unchecked)
        self._loading = False
        self._collect()

    def select_all(self): self._set_all(lambda c: True)
    def select_none(self): self._set_all(lambda c: False)
    def invert(self): self._set_all(lambda c: not c)

    def _apply_filter(self, text):
        t = text.lower().strip()
        for r in range(self.table.rowCount()):
            self.table.setRowHidden(r, bool(t) and t not in self.table.item(r, 1).text().lower())

    def _refresh_match(self):
        for r in range(self.table.rowCount()):
            key = self.table.item(r, 1).data(Qt.UserRole)
            e = next((x for x in self.ctx.entries if x.key == key), None)
            it = self.table.item(r, 4)
            if e is None or it is None:
                continue
            if self.ctx.sheet is None:
                it.setText("—")
                it.setForeground(QColor(130, 130, 130))
                continue
            m = self.ctx.match.for_slide(e.slide_name) if self.ctx.match else None
            ok = m is not None and m.row is not None
            it.setText({"matched": "matched", "manual": "linked by hand",
                        "duplicate": "duplicate rows", "no row": "no row in sheet"}[m.status] if m else "")
            it.setForeground(GREEN if ok and m.status != "duplicate" else (AMBER if ok else RED))


class SheetStep(QWidget):
    """Step 2: optional study sheet and slide-to-row matching."""

    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        self.path_label = QLabel("No sheet loaded (optional)")
        b1 = QPushButton("Choose CSV…")
        b1.clicked.connect(self.browse)
        b2 = QPushButton("Skip sheet")
        b2.clicked.connect(self.ctx.clear_sheet)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Slide", "Sheet row", "Group", "Sample", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 160)
        self.table.setColumnWidth(2, 80)
        self.table.setColumnWidth(3, 80)
        self.table.setColumnWidth(4, 150)
        self.unmatched = QLabel("")
        self.unmatched.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(b1)
        top.addWidget(b2)
        top.addWidget(self.path_label, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.msg)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.unmatched)
        ctx.changed.connect(self.refresh)

    def browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Study sheet", os.path.dirname(self.ctx.project.csv_path) or self.ctx.project.folder,
                                           "Sheets (*.csv *.tsv *.txt);;All files (*)")
        if p:
            self.ctx.load_sheet_file(p)

    def refresh(self):
        c = self.ctx
        self.path_label.setText(c.project.csv_path or "No sheet loaded (optional)")
        self.msg.setText(c.sheet_error)
        self.msg.setStyleSheet("color: #b02828;")
        names = []
        for e in c.selected_entries():
            if e.slide_name not in names:
                names.append(e.slide_name)
        self.table.blockSignals(True)
        self.table.setRowCount(len(names))
        for r, n in enumerate(names):
            self.table.setItem(r, 0, _item(n))
            m = c.match.for_slide(n) if c.match else None
            row = m.row if m else None
            combo = QComboBox()
            combo.setEnabled(c.sheet is not None)
            combo.addItem("(no row)", -1)
            if c.sheet:
                for sr in c.sheet.rows:
                    combo.addItem(f"{sr.get('Slide ID')}  ·  sample {sr.get('Sample ID')}", sr.index)
                combo.setCurrentIndex(0 if row is None else combo.findData(row.index))
            combo.currentIndexChanged.connect(lambda _i, name=n, cb=combo: self._link(name, cb.currentData()))
            self.table.setCellWidget(r, 1, combo)
            self.table.setItem(r, 2, _item(row.get("Group ID") if row else ""))
            self.table.setItem(r, 3, _item(row.get("Sample ID") if row else ""))
            st = _item("—" if c.sheet is None else (m.status if m else ""))
            if c.sheet is not None:
                st.setForeground(GREEN if m and m.status == "matched" else (AMBER if row else RED))
            self.table.setItem(r, 4, st)
        self.table.blockSignals(False)
        if c.match and c.match.unmatched_rows:
            ids = ", ".join(r.get("Slide ID") for r in c.match.unmatched_rows[:12])
            self.unmatched.setText(f"Sheet rows with no selected slide ({len(c.match.unmatched_rows)}): {ids}")
        else:
            self.unmatched.setText("")

    def _link(self, name, row_index):
        ov = self.ctx.project.sheet_overrides
        if row_index is None or row_index < 0:
            ov.pop(name, None)
        else:
            ov[name] = int(row_index)
        self.ctx.rematch()


class OptionsStep(QWidget):
    """Step 3: what to export and how."""

    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        o = ctx.project.options
        self.overview = QCheckBox("Include an overview of the whole region")
        self.ov_width = QSpinBox()
        self.ov_width.setRange(200, 20000)
        self.ov_width.setSingleStep(100)
        self.ov_width.setSuffix(" px wide")
        self.n_rois = QSpinBox()
        self.n_rois.setRange(1, 12)
        self.chan_box = QGroupBox("Channels")
        self.chan_lay = QVBoxLayout(self.chan_box)
        self.chan_checks: dict[str, QCheckBox] = {}
        self.merge = QCheckBox("Merge")
        self.fmt = QComboBox()
        self.fmt.addItem("TIFF", "tiff")
        self.fmt.addItem("PNG", "png")
        self.fmt.addItem("JPG (8-bit)", "jpg")
        self.depth = QComboBox()
        self.depth.addItem("16-bit (raw intensities)", 16)
        self.depth.addItem("8-bit (contrast applied)", 8)
        self.fixed = QRadioButton("Same brightness window for every slide (set on the reference slide)")
        self.auto = QRadioButton("Automatic window for each image")
        self.outdir = QLineEdit()
        self.outdir.setPlaceholderText("Default: an \"export\" folder inside the scan folder")
        ob =QPushButton("Browse…")
        ob.clicked.connect(self._browse_out)
        self.example = QLabel("")
        self.example.setStyleSheet("color: #666;")
        form = QFormLayout()
        form.addRow("Views", self.overview)
        form.addRow("Overview size", self.ov_width)
        form.addRow("Zoomed ROIs per slide", self.n_rois)
        form.addRow("File format", self.fmt)
        form.addRow("Bit depth", self.depth)
        form.addRow("Contrast (8-bit and merge)", self.fixed)
        form.addRow("", self.auto)
        orow = QHBoxLayout()
        orow.addWidget(self.outdir, 1)
        orow.addWidget(ob)
        form.addRow("Output folder", orow)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.chan_box)
        lay.addWidget(self.merge)
        lay.addWidget(QLabel("Example file name:"))
        lay.addWidget(self.example)
        lay.addStretch(1)
        self._load(o)
        for w in (self.overview, self.merge, self.fixed, self.auto):
            w.toggled.connect(self._store)
        for w in (self.ov_width, self.n_rois):
            w.valueChanged.connect(self._store)
        for w in (self.fmt, self.depth):
            w.currentIndexChanged.connect(self._store)
        self.outdir.editingFinished.connect(self._store)
        ctx.changed.connect(self._sync_channels)
        ctx.reset.connect(self._reload)
        self.refresh = self._reload

    def _reload(self):
        self._load(self.ctx.project.options)

    def _load(self, o):
        self._block(True)
        self.overview.setChecked(o.overview)
        self.ov_width.setValue(o.overview_width_px)
        self.n_rois.setValue(o.n_rois)
        self.merge.setChecked(o.merge)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(o.fmt)))
        self.depth.setCurrentIndex(max(0, self.depth.findData(o.bit_depth)))
        (self.fixed if o.contrast == "fixed" else self.auto).setChecked(True)
        self.outdir.setText(o.output_dir)
        self._block(False)
        self._update_enabled()

    def _block(self, on):
        for w in (self.overview, self.merge, self.fixed, self.auto, self.ov_width, self.n_rois,
                  self.fmt, self.depth, self.outdir):
            w.blockSignals(on)

    def _update_enabled(self):
        self.ov_width.setEnabled(self.overview.isChecked())
        jpg = self.fmt.currentData() == "jpg"
        self.depth.setEnabled(not jpg)
        if jpg:
            self.depth.setCurrentIndex(self.depth.findData(8))

    def _browse_out(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.outdir.text() or self.ctx.project.folder)
        if d:
            self.outdir.setText(d)
            self._store()

    def _store(self, *_):
        o = self.ctx.project.options
        o.overview = self.overview.isChecked()
        o.overview_width_px = self.ov_width.value()
        o.n_rois = self.n_rois.value()
        o.merge = self.merge.isChecked()
        o.fmt = self.fmt.currentData()
        o.bit_depth = self.depth.currentData()
        o.contrast = "fixed" if self.fixed.isChecked() else "auto"
        o.output_dir = self.outdir.text().strip()
        o.channels = [n for n, c in self.chan_checks.items() if c.isChecked()]
        self._update_enabled()
        self._example()

    def _sync_channels(self):
        names: list[str] = []
        for e in self.ctx.selected_entries():
            for n in e.region.channel_names:
                if n not in names:
                    names.append(n)
        if list(self.chan_checks) != names:
            keep = set(self.ctx.project.options.channels)
            for c in self.chan_checks.values():
                self.chan_lay.removeWidget(c)
                c.setParent(None)
                c.deleteLater()
            self.chan_checks = {}
            for n in names:
                c = QCheckBox(n)
                c.setChecked((n in keep) if keep else True)
                c.toggled.connect(self._store)
                self.chan_lay.addWidget(c)
                self.chan_checks[n] = c
            self._store()
        else:
            self._example()

    def _example(self):
        sel = self.ctx.selected_entries()
        if not sel:
            self.example.setText("")
            return
        e = sel[0]
        chans = list(self.chan_checks) or e.region.channel_names
        sh, row = self.ctx.sheet, self.ctx.row_for(e.slide_name)
        ext = {"tiff": "tif"}.get(self.fmt.currentData(), self.fmt.currentData())
        lab = channel_label(chans[0], row, sh) if chans else "Channel"
        self.example.setText("\n".join([
            filename(e.slide_name, row, lab, ext, roi=1, region=e.region.index if e.multi else None),
            filename(e.slide_name, row, "Merge", ext, roi=1, region=e.region.index if e.multi else None),
        ]))
