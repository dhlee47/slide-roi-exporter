"""Step 5: summary, warnings and running the export."""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from .. import geometry
from ..exporter import Job, Result, default_output_dir, export_all, planned_files
from .context import Context


class ExportWorker(QThread):
    progress = Signal(int, int, str)
    finished_result = Signal(object)

    def __init__(self, **kw):
        super().__init__()
        self.kw = kw
        self.cancel_event = threading.Event()

    def run(self):
        res = export_all(cancel=self.cancel_event,
                         progress=lambda d, t, p: self.progress.emit(d, t, p), **self.kw)
        self.finished_result.emit(res)


class ExportStep(QWidget):
    def __init__(self, ctx: Context):
        super().__init__()
        self.ctx = ctx
        self.worker: ExportWorker | None = None
        self._t0 = 0.0
        self._n_jobs = 0
        self.clock = QLabel("")
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.note = QLabel("")
        self.warn = QPlainTextEdit()
        self.warn.setReadOnly(True)
        self.warn.setMaximumHeight(130)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.bar = QProgressBar()
        self.export_btn = QPushButton("Export")
        self.export_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setEnabled(False)
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.clicked.connect(self._open)
        row = QHBoxLayout()
        row.addWidget(self.export_btn)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        row.addWidget(self.open_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.summary)
        lay.addWidget(QLabel("Warnings"))
        lay.addWidget(self.warn)
        lay.addLayout(row)
        lay.addWidget(self.bar)
        lay.addWidget(self.clock)
        lay.addWidget(self.log, 1)

    # -- plan ----------------------------------------------------------------------
    def _plan(self):
        c = self.ctx
        o = c.project.options
        rois = c.project.rois[:o.n_rois]
        jobs = []
        ref_e = next((x for x in c.entries if x.key == c.project.reference), None)
        ref_size = tuple(ref_e.region.size_um) if ref_e else None
        for e in c.selected_entries():
            jobs.append(Job(e.key, e.slide_name, e.region, c.row_for(e.slide_name), e.multi,
                            c.project.placements.get(e.key), ref_size))
        chans = o.channels or None
        out = default_output_dir(c.project.folder, o)
        files = planned_files(jobs, rois, o, c.sheet, out, chans)
        return jobs, rois, chans, out, files

    def refresh(self):
        jobs, rois, chans, out, files = self._plan()
        o = self.ctx.project.options
        nch = len(chans) if chans else (len(jobs[0].region.channel_names) if jobs else 0)
        views = f"{len(rois)} ROI(s)" + (" + overview" if o.overview else "")
        self.summary.setText(f"{len(jobs)} slide(s) × {views} × ({nch} channel(s)"
                             f"{' + merge' if o.merge else ''}) = {len(files)} files\nOutput: {out}")
        lines = []
        ref = self.ctx.project.reference
        refe = next((e for e in self.ctx.entries if e.key == ref), None)
        ref_px = refe.region.um_per_px if refe else 0.325
        for j in jobs:
            for roi in rois:
                cx, cy, rot, flip = geometry.target_pose(roi, j.placement)
                m = geometry.roi_matrix(cx, cy, roi.width_um, roi.height_um, rot, flip, ref_px,
                                        j.region.pixel_size_um)
                w, h = geometry.out_size_px(roi.width_um, roi.height_um, ref_px)
                f = geometry.fraction_inside(j.region, m, w, h)
                if f < 0.999:
                    lines.append(f"{roi.name} on {j.key}: {f * 100:.0f}% of the ROI is inside the scan")
        thr = 0.85
        need = [j.key for j in jobs if j.key != ref and (j.placement is None or
                (not j.placement.accepted and (j.placement.confidence or 0) < thr))]
        if need and rois:
            lines.append(f"{len(need)} slide(s) have no confirmed placement: {', '.join(need[:10])}"
                         f"{'…' if len(need) > 10 else ''}. Check them in step 5.")
        if not rois and not o.overview:
            lines.append("Nothing to export: draw an ROI in step 4 or turn on the overview in step 3.")
        self.warn.setPlainText("\n".join(lines) if lines else "None")
        self.export_btn.setEnabled(bool(files) and not (self.worker and self.worker.isRunning()))

    # -- run -----------------------------------------------------------------------
    def start(self):
        jobs, rois, chans, out, files = self._plan()
        if not files:
            return
        existing = "overwrite"
        have = [f for f in files if os.path.exists(f)]
        if have:
            box = QMessageBox(self)
            box.setWindowTitle("Files already exist")
            box.setText(f"{len(have)} of the {len(files)} files already exist in the output folder.")
            ow = box.addButton("Overwrite them", QMessageBox.DestructiveRole)
            sk = box.addButton("Skip existing", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is ow:
                existing = "overwrite"
            elif box.clickedButton() is sk:
                existing = "skip"
            else:
                return
        refe = next(e for e in self.ctx.entries if e.key == self.ctx.project.reference) \
            if self.ctx.project.reference else self.ctx.selected_entries()[0]
        self.bar.setMaximum(len(files))
        self.bar.setValue(0)
        self.log.clear()
        self.export_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.worker = ExportWorker(jobs=jobs, rois=rois, opts=self.ctx.project.options, sheet=self.ctx.sheet,
                                   out_dir=out, ref_um_per_px=refe.region.um_per_px, channels=chans,
                                   existing=existing, workers=min(4, os.cpu_count() or 2))
        self.worker.progress.connect(self._progress)
        self.worker.finished_result.connect(self._done)
        self._t0 = time.perf_counter()
        self._n_jobs = len(jobs)
        self.clock.setText("Elapsed 0:00")
        self.timer.start()
        self.worker.start()

    @staticmethod
    def _fmt_time(sec: float) -> str:
        sec = int(round(sec))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    def _tick(self):
        el = time.perf_counter() - self._t0
        done, total = self.bar.value(), self.bar.maximum()
        txt = f"Elapsed {self._fmt_time(el)}"
        if done >= 3 and total > done:
            txt += f", about {self._fmt_time(el / done * (total - done))} remaining"
        self.clock.setText(txt)

    def _progress(self, done, total, path):
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        self.log.appendPlainText(os.path.basename(path))

    def _cancel(self):
        if self.worker:
            self.worker.cancel_event.set()
            self.cancel_btn.setEnabled(False)

    def _done(self, res: Result):
        self.timer.stop()
        el = time.perf_counter() - self._t0
        self.clock.setText(f"Finished in {self._fmt_time(el)}")
        self.cancel_btn.setEnabled(False)
        self.export_btn.setEnabled(True)
        msg = f"{'Cancelled. ' if res.cancelled else 'Done. '}{len(res.written)} written, {len(res.skipped)} skipped"
        if res.errors:
            msg += f", {len(res.errors)} slide(s) with errors:\n" + "\n".join(f"  {k}: {m}" for k, m in res.errors)
        self.log.appendPlainText(msg)
        n = len(res.written)
        if n:
            per = f", {el / self._n_jobs:.1f} s per slide" if self._n_jobs else ""
            self.log.appendPlainText(f"Runtime: {self._fmt_time(el)} ({el:.1f} s) for {n} file(s), "
                                     f"{el / n:.2f} s per file{per}.")

    def _open(self):
        out = default_output_dir(self.ctx.project.folder, self.ctx.project.options)
        os.makedirs(out, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(out))
