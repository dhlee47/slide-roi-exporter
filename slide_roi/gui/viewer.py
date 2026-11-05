"""Zoomable multichannel preview with per-channel toggles, colours and brightness."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QGraphicsPixmapItem, QGridLayout, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from ..project import DEFAULT_COLORS
from ..render import auto_limits, merge_rgb


class ImageView(QGraphicsView):
    """Pan with left-drag, zoom with the wheel (about the cursor)."""

    rect_drawn = Signal(QRectF)

    def __init__(self):
        super().__init__()
        self._draw = False
        self._start = None
        self._rubber = None
        self.setScene(QGraphicsScene(self))
        self._item: QGraphicsPixmapItem | None = None
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(20, 20, 20))
        self._fitted = True

    def set_image(self, img: QImage, keep_view: bool):
        pm = QPixmap.fromImage(img)
        if self._item is None:
            self._item = self.scene().addPixmap(pm)
        else:
            self._item.setPixmap(pm)
        self.scene().setSceneRect(self._item.boundingRect())
        if not keep_view:
            self.fit()

    def fit(self):
        if self._item is not None:
            self.fitInView(self._item, Qt.KeepAspectRatio)
            self._fitted = True

    def set_draw_mode(self, on: bool):
        self._draw = on
        self.setDragMode(QGraphicsView.NoDrag if on else QGraphicsView.ScrollHandDrag)
        self.viewport().setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)

    def mousePressEvent(self, e):
        if self._draw and e.button() == Qt.LeftButton:
            self._start = self.mapToScene(e.position().toPoint())
            self._rubber = self.scene().addRect(QRectF(self._start, self._start), QPen(QColor(255, 235, 0), 2, Qt.DashLine))
            self._rubber.pen().setCosmetic(True)
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._draw and self._rubber is not None:
            self._rubber.setRect(QRectF(self._start, self.mapToScene(e.position().toPoint())).normalized())
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._draw and self._rubber is not None:
            r = self._rubber.rect()
            self.scene().removeItem(self._rubber)
            self._rubber = None
            self.set_draw_mode(False)
            if r.width() > 4 and r.height() > 4:
                self.rect_drawn.emit(r)
            return
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e):
        f = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.scale(f, f)
        self._fitted = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fitted:
            self.fit()


class ChannelRow(QWidget):
    """One channel: show/hide, merge colour, and a display window (black and white point = the LUT range)."""
    changed = Signal()
    STEPS = 1000

    def __init__(self, name: str, color: tuple[int, int, int]):
        super().__init__()
        self.name = name
        self.color = color
        self.vmax = 1.0
        self.auto = (0.0, 1.0)
        self.check = QCheckBox(name)
        self.check.setChecked(True)
        self.swatch = QPushButton()
        self.swatch.setFixedSize(22, 22)
        self.swatch.setToolTip("Merge colour")
        self.reset = QPushButton("Auto")
        self.reset.setFixedHeight(22)
        self.reset.setToolTip("Reset the display window to automatic")
        self.lo = QSlider(Qt.Horizontal)
        self.hi = QSlider(Qt.Horizontal)
        for sl in (self.lo, self.hi):
            sl.setRange(0, self.STEPS)
        self.lo.setToolTip("Black point: values at or below this are black")
        self.hi.setToolTip("White point: values at or above this are full brightness")
        self.lo_val, self.hi_val = QLabel(""), QLabel("")
        for l in (self.lo_val, self.hi_val):
            l.setFixedWidth(46)
            l.setStyleSheet("color: #666; font-size: 10px;")
        top = QHBoxLayout()
        top.addWidget(self.check, 1)
        top.addWidget(self.reset)
        top.addWidget(self.swatch)
        g = QGridLayout()
        g.setContentsMargins(14, 0, 0, 0)
        g.addWidget(QLabel("Black"), 0, 0)
        g.addWidget(self.lo, 0, 1)
        g.addWidget(self.lo_val, 0, 2)
        g.addWidget(QLabel("White"), 1, 0)
        g.addWidget(self.hi, 1, 1)
        g.addWidget(self.hi_val, 1, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 6)
        lay.setSpacing(0)
        lay.addLayout(top)
        lay.addLayout(g)
        self._paint()
        self.check.toggled.connect(self.changed)
        self.lo.valueChanged.connect(self._moved)
        self.hi.valueChanged.connect(self._moved)
        self.swatch.clicked.connect(self._pick)
        self.reset.clicked.connect(lambda: self.set_window(*self.auto))

    # slider position <-> intensity (square-law so the dim end, where fluorescence lives, has finer steps)
    def _to_val(self, s: int) -> float:
        return self.vmax * (s / self.STEPS) ** 2

    def _to_pos(self, v: float) -> int:
        return int(round(self.STEPS * (max(v, 0.0) / self.vmax) ** 0.5)) if self.vmax > 0 else 0

    def set_range(self, vmax: float, auto: tuple[float, float]):
        self.vmax = max(float(vmax), 1.0)
        self.auto = (float(auto[0]), float(auto[1]))

    def set_window(self, lo: float, hi: float, emit: bool = True):
        self.lo.blockSignals(True)
        self.hi.blockSignals(True)
        self.lo.setValue(self._to_pos(lo))
        self.hi.setValue(self._to_pos(hi))
        self.lo.blockSignals(False)
        self.hi.blockSignals(False)
        self._labels()
        if emit:
            self.changed.emit()

    def window(self) -> tuple[float, float]:
        lo, hi = self._to_val(self.lo.value()), self._to_val(self.hi.value())
        if hi <= lo:
            hi = lo + max(self.vmax / self.STEPS ** 2, 1e-6)
        return lo, hi

    def _moved(self):
        if self.lo.value() >= self.hi.value():          # keep black below white
            sender = self.sender()
            (self.hi if sender is self.lo else self.lo).blockSignals(True)
            if sender is self.lo:
                self.hi.setValue(min(self.STEPS, self.lo.value() + 1))
            else:
                self.lo.setValue(max(0, self.hi.value() - 1))
            (self.hi if sender is self.lo else self.lo).blockSignals(False)
        self._labels()
        self.changed.emit()

    def _labels(self):
        lo, hi = self.window()
        self.lo_val.setText(f"{lo:.0f}")
        self.hi_val.setText(f"{hi:.0f}")

    def _paint(self):
        r, g, b = self.color
        self.swatch.setStyleSheet(f"background-color: rgb({r},{g},{b}); border: 1px solid #666;")

    def _pick(self):
        c = QColorDialog.getColor(QColor(*self.color), self, f"{self.name} colour")
        if c.isValid():
            self.color = (c.red(), c.green(), c.blue())
            self._paint()
            self.changed.emit()


class MultiChannelViewer(QWidget):
    """Image on the left, channel controls on the right."""

    colors_changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.view = ImageView()
        self.arrays: dict[str, np.ndarray] = {}
        self.auto: dict[str, tuple[float, float]] = {}
        self.user_limits: dict[str, tuple[float, float]] = {}
        self.rows: dict[str, ChannelRow] = {}
        self.colors = dict(DEFAULT_COLORS)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.panel = QVBoxLayout()
        side = QWidget()
        side.setFixedWidth(280)
        sl = QVBoxLayout(side)
        self.sl = sl
        sl.addWidget(QLabel("Channels (colour and display window)"))
        sl.addLayout(self.panel)
        fit = QPushButton("Fit to window")
        fit.clicked.connect(self.view.fit)
        sl.addWidget(fit)
        sl.addWidget(self.info)
        sl.addStretch(1)
        lay = QHBoxLayout(self)
        lay.addWidget(self.view, 1)
        lay.addWidget(side)

    def set_colors(self, colors: dict):
        self.colors = {k: tuple(v) for k, v in colors.items()}
        for n, r in self.rows.items():
            if n in self.colors:
                r.color = self.colors[n]
                r._paint()
        self._render(keep_view=True)

    def set_limits(self, limits: dict):
        """Display windows to use for channels (raw intensity units); others stay automatic."""
        self.user_limits = {k: (float(v[0]), float(v[1])) for k, v in (limits or {}).items()}
        if self.rows and self.arrays:
            self._apply_windows()
            self._render(keep_view=True)

    def _apply_windows(self):
        for n, row in self.rows.items():
            if n not in self.arrays:
                continue
            a = self.arrays[n]
            row.set_range(max(float(a.max()), self.auto[n][1] * 1.5, 1.0), self.auto[n])
            row.set_window(*self.user_limits.get(n, self.auto[n]), emit=False)

    def show_arrays(self, arrays: dict[str, np.ndarray], info: str = ""):
        self.arrays = arrays
        self.auto = {n: auto_limits(a) for n, a in arrays.items()}
        # rebuild rows only if the channel set changed
        if list(self.rows) != list(arrays):
            while self.panel.count():
                w = self.panel.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.rows = {}
            for n in arrays:
                row = ChannelRow(n, self.colors.get(n, (255, 255, 255)))
                row.changed.connect(self._on_row_changed)
                self.panel.addWidget(row)
                self.rows[n] = row
        self._apply_windows()
        self.info.setText(info)
        self._render(keep_view=False)

    def _on_row_changed(self):
        for n, r in self.rows.items():
            self.colors[n] = r.color
        self.user_limits.update(self.current_limits())
        self.colors_changed.emit(dict(self.colors))
        self._render(keep_view=True)

    def current_limits(self) -> dict[str, tuple[float, float]]:
        return {n: (self.rows[n].window() if n in self.rows else self.auto[n]) for n in self.auto}

    def _render(self, keep_view: bool):
        act = {n: self.arrays[n] for n, r in self.rows.items() if r.check.isChecked() and n in self.arrays}
        if not act:
            h, w = next(iter(self.arrays.values())).shape[:2] if self.arrays else (10, 10)
            rgb = np.zeros((h, w, 3), np.uint8)
        else:
            rgb = merge_rgb(act, self.current_limits(), {n: r.color for n, r in self.rows.items()})
        rgb = np.ascontiguousarray(rgb)
        h, w, _ = rgb.shape
        img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self.view.set_image(img, keep_view)
