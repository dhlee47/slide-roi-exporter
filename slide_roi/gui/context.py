"""Shared state for the wizard: project, scanned slides, sheet and matches."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from ..project import Project, load_project, save_project
from ..sheet import MatchResult, Sheet, load_sheet, match_slides
from ..slide import Region, Slide


@dataclass
class Entry:
    """One selectable image: a scan region of a slide."""
    key: str                  # "Image_02", or "Image_23#2" when the slide has several regions
    slide_name: str           # "Image_23" (matches the sheet)
    region: Region
    multi: bool

    @property
    def label(self) -> str:
        return f"{self.slide_name} · region {self.region.index}" if self.multi else self.slide_name


def autosave_path(folder: str) -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    h = hashlib.md5(os.path.abspath(folder).lower().encode()).hexdigest()[:12]
    return os.path.join(base, "SlideRoiExporter", "autosave", f"{h}.sroi")


class Context(QObject):
    changed = Signal()                 # selection, sheet or options changed
    entries_added = Signal(list)       # new Entry objects (while scanning)
    reset = Signal()                   # a new folder or project was loaded

    def __init__(self):
        super().__init__()
        self.project = Project()
        self.slides: list[Slide] = []
        self.entries: list[Entry] = []
        self.sheet: Sheet | None = None
        self.match: MatchResult | None = None
        self.sheet_error = ""
        self.path = ""                 # explicit project file, if any

    # -- slides ----------------------------------------------------------
    def clear_slides(self):
        self.slides, self.entries = [], []
        self.reset.emit()

    def add_slide(self, slide: Slide):
        scans = slide.scans
        if not scans:
            return
        self.slides.append(slide)
        new = [Entry(slide.name if len(scans) == 1 else f"{slide.name}#{r.index}",
                     slide.name, r, len(scans) > 1) for r in scans]
        self.entries += new
        self.entries_added.emit(new)

    def selected_entries(self) -> list[Entry]:
        sel = set(self.project.selected)
        return [e for e in self.entries if e.key in sel]

    def set_selected(self, keys: list[str]):
        self.project.selected = keys
        self.rematch()

    # -- sheet -----------------------------------------------------------
    def load_sheet_file(self, path: str):
        self.sheet_error = ""
        try:
            self.sheet = load_sheet(path)
            self.project.csv_path = path
        except (OSError, ValueError) as e:
            self.sheet = None
            self.sheet_error = str(e)
        self.rematch()

    def clear_sheet(self):
        self.sheet, self.sheet_error = None, ""
        self.project.csv_path = ""
        self.project.sheet_overrides = {}
        self.rematch()

    def rematch(self):
        names = sorted({e.slide_name for e in self.entries}, key=lambda s: [e.slide_name for e in self.entries].index(s))
        self.match = match_slides(names, self.sheet, self.project.sheet_overrides)
        self.changed.emit()

    def row_for(self, slide_name: str):
        m = self.match.for_slide(slide_name) if self.match else None
        return m.row if m else None

    # -- persistence -----------------------------------------------------
    def save(self, path: str | None = None):
        path = path or self.path
        if path:
            save_project(self.project, path)
            self.path = path

    def autosave(self):
        if self.project.folder:
            p = autosave_path(self.project.folder)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            save_project(self.project, p)

    def load_autosave(self, folder: str) -> bool:
        p = autosave_path(folder)
        if os.path.exists(p):
            try:
                self.project = load_project(p)
                self.project.folder = folder
                return True
            except (OSError, ValueError):
                pass
        return False
