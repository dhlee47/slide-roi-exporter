"""Main window: step bar, pages, Back/Next, project menu."""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow,
                               QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from ..project import Project, add_recent, get_recent, load_project
from .context import Context
from .step_export import ExportStep
from .step_review import ReviewStep
from .step_roi import ReferenceStep
from .steps import FolderStep, OptionsStep, SheetStep

STEPS = ["1  Slides", "2  Study sheet", "3  Export options", "4  Draw ROIs", "5  Review placements", "6  Export"]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Slide ROI Exporter")
        self.resize(1200, 780)
        self.ctx = Context()
        self.pages = [FolderStep(self.ctx), SheetStep(self.ctx), OptionsStep(self.ctx), ReferenceStep(self.ctx),
                      ReviewStep(self.ctx), ExportStep(self.ctx)]
        self.stack = QStackedWidget()
        bar = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, name in enumerate(STEPS):
            b = QPushButton(name)
            b.setCheckable(True)
            self.group.addButton(b, i)
            bar.addWidget(b)
            self.stack.addWidget(self.pages[i])
        self.group.idClicked.connect(self.go)
        self.back = QPushButton("Back")
        self.next = QPushButton("Next")
        self.back.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        self.next.clicked.connect(lambda: self.go(self.stack.currentIndex() + 1))
        nav = QHBoxLayout()
        nav.addWidget(self.back)
        nav.addStretch(1)
        nav.addWidget(self.next)
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.addLayout(bar)
        lay.addWidget(self.stack, 1)
        lay.addLayout(nav)
        self.setCentralWidget(root)
        self._menu()
        self.pages[0].folder_chosen.connect(self._on_folder)
        self.ctx.changed.connect(self._update_nav)
        self.go(0)

    # -- navigation ------------------------------------------------------
    def go(self, i: int):
        i = max(0, min(i, len(STEPS) - 1))
        self.stack.setCurrentIndex(i)
        self.group.button(i).setChecked(True)
        page = self.pages[i]
        if hasattr(page, "refresh"):
            page.refresh()
        self._update_nav()
        self.ctx.autosave()

    def _update_nav(self):
        i = self.stack.currentIndex()
        has = bool(self.ctx.project.selected)
        self.back.setEnabled(i > 0)
        self.next.setEnabled(i < len(STEPS) - 1 and has)
        for k in range(1, len(STEPS)):
            self.group.button(k).setEnabled(has)

    def _on_folder(self, folder: str):
        self.setWindowTitle(f"Slide ROI Exporter — {os.path.basename(folder)}")

    # -- menu ------------------------------------------------------------
    def _menu(self):
        m = self.menuBar().addMenu("&File")
        for text, fn, key in (("Open folder…", self.pages[0].browse, "Ctrl+O"),
                              ("Open project…", self.open_project, "Ctrl+Shift+O"),
                              ("Save project", self.save_project, QKeySequence.Save),
                              ("Save project as…", self.save_project_as, "Ctrl+Shift+S")):
            a = QAction(text, self)
            a.setShortcut(key)
            a.triggered.connect(fn)
            m.addAction(a)
        self.recent_menu = m.addMenu("Recent projects")
        m.aboutToShow.connect(self._fill_recent)
        m.addSeparator()
        q = QAction("Quit", self)
        q.triggered.connect(self.close)
        m.addAction(q)

    def _fill_recent(self):
        self.recent_menu.clear()
        items = get_recent()
        self.recent_menu.setEnabled(bool(items))
        for p in items:
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, path=p: self.load_project_file(path))

    def open_project(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open project", "", "Slide ROI projects (*.sroi)")
        if p:
            self.load_project_file(p)

    def load_project_file(self, path: str):
        try:
            proj = load_project(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Open project", f"Couldn't open this project.\n{e}")
            return
        missing = proj.missing_paths()
        if proj.folder in missing:
            d = QFileDialog.getExistingDirectory(self, "The scan folder has moved. Choose its new location")
            if not d:
                return
            proj.folder = d
        self.ctx.project = proj
        self.ctx.path = path
        self.ctx.sheet, self.ctx.sheet_error = None, ""
        add_recent(path)
        self.pages[0].open_folder(proj.folder, keep_project=True)
        self.go(0)

    def save_project(self):
        if not self.ctx.path:
            return self.save_project_as()
        self.ctx.save()
        add_recent(self.ctx.path)

    def save_project_as(self):
        start = os.path.join(self.ctx.project.folder or "", "project.sroi")
        p, _ = QFileDialog.getSaveFileName(self, "Save project", start, "Slide ROI projects (*.sroi)")
        if p:
            self.ctx.save(p)
            add_recent(p)

    def closeEvent(self, e):
        self.ctx.autosave()
        super().closeEvent(e)


def main(argv=None):
    app = QApplication(argv or sys.argv)
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        w.pages[0].open_folder(sys.argv[1])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
