"""Editable ROI rectangles drawn on the preview (move, resize from the corner, rotate via spin box)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsLineItem, QGraphicsRectItem,
                               QGraphicsSimpleTextItem)

COLORS = [QColor(255, 235, 0), QColor(0, 230, 230), QColor(255, 60, 255), QColor(255, 140, 0),
          QColor(140, 255, 0), QColor(255, 255, 255)]


class _Handle(QGraphicsRectItem):
    """Corner handle; dragging it resizes the ROI about its centre."""

    def __init__(self, parent: "RoiItem"):
        super().__init__(-5, -5, 10, 10, parent)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setBrush(QBrush(parent.color))
        self.setPen(QPen(Qt.black, 1))
        self.setCursor(Qt.SizeFDiagCursor)

    def mousePressEvent(self, e):
        e.accept()

    def mouseMoveEvent(self, e):
        roi: RoiItem = self.parentItem()
        p = roi.mapFromScene(e.scenePos())
        hw, hh = max(abs(p.x()), 4.0), max(abs(p.y()), 4.0)
        if roi.lock_aspect and roi.half_h > 0:
            hh = hw * roi.half_h / roi.half_w
        roi.set_half_size(hw, hh)
        roi.notify()


class RoiItem(QGraphicsRectItem):
    """ROI centred on its own origin so that rotation and resizing happen about the centre."""

    def __init__(self, index: int, cx: float, cy: float, half_w: float, half_h: float,
                 rotation: float, on_change: Callable[["RoiItem"], None]):
        super().__init__()
        self.index = index
        self.color = COLORS[index % len(COLORS)]
        self.on_change = on_change
        self.lock_aspect = True
        self.half_w, self.half_h = half_w, half_h
        pen = QPen(self.color, 2)
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setBrush(QBrush(QColor(self.color.red(), self.color.green(), self.color.blue(), 40)))
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable
                      | QGraphicsItem.ItemSendsGeometryChanges)
        self.setPos(cx, cy)
        self.setRotation(rotation)
        self.handle = _Handle(self)
        self.tick = QGraphicsLineItem(self)          # marks the top edge so rotation and mirroring are visible
        tp = QPen(self.color, 3)
        tp.setCosmetic(True)
        self.tick.setPen(tp)
        self.label = QGraphicsSimpleTextItem(str(index + 1), self)
        self.label.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.label.setBrush(QBrush(self.color))
        self.set_half_size(half_w, half_h)
        self._quiet = False

    def set_half_size(self, hw: float, hh: float):
        self.half_w, self.half_h = hw, hh
        self.setRect(QRectF(-hw, -hh, 2 * hw, 2 * hh))
        self.handle.setPos(hw, hh)
        self.tick.setLine(0, -hh, 0, -hh * 0.6)
        self.label.setPos(-hw + 3, -hh + 3)

    def notify(self):
        if self.on_change and not getattr(self, "_quiet", False):
            self.on_change(self)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.notify()
        return super().itemChange(change, value)

    def mousePressEvent(self, e):
        self.setSelected(True)
        super().mousePressEvent(e)
