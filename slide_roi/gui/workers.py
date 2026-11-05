"""Background threads: folder scan and preview loading."""
from __future__ import annotations

import dataclasses
import os

from PySide6.QtCore import QThread, Signal

from ..slide import Region, list_vsi, open_slide


class ScanWorker(QThread):
    progress = Signal(int, int)        # done, total
    slide_ready = Signal(object)       # Slide
    slide_failed = Signal(str, str)    # file name, message

    def __init__(self, folder: str):
        super().__init__()
        self.folder = folder
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            files = list_vsi(self.folder)
        except OSError as e:
            self.slide_failed.emit(self.folder, str(e))
            return
        for i, f in enumerate(files):
            if self._stop:
                return
            try:
                self.slide_ready.emit(open_slide(f))
            except Exception as e:  # keep scanning; report the broken slide
                self.slide_failed.emit(os.path.basename(f), str(e))
            self.progress.emit(i + 1, len(files))


class PreviewWorker(QThread):
    """Reads every channel of one region at a coarse level, on its own file handle."""
    done = Signal(str, object, int)    # entry key, {channel name: array}, level
    failed = Signal(str, str)

    def __init__(self, key: str, region: Region, max_dim: int = 2000):
        super().__init__()
        self.key = key
        self.region = dataclasses.replace(region, _ets=None)   # private EtsFile: threads must not share one
        self.max_dim = max_dim

    def run(self):
        try:
            r = self.region
            lvl = r.level_for_max_dim(self.max_dim)
            w, h = r.level_size(lvl)
            data = {name: r.read(lvl, i, 0, 0, w, h) for i, name in enumerate(r.channel_names)}
            r.ets.close()
            self.done.emit(self.key, data, lvl)
        except Exception as e:
            self.failed.emit(self.key, str(e))
