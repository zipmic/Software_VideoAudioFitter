"""Filmstrimmel over hele videoen med det udsnit der bruges markeret.

Her kan man se hvad videoen indeholder, og trække det stykke man vil bruge
hen til det rigtige sted - fx når videoen er 10 sekunder og der kun er
plads til 5.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

FRAME_H = 62
CELL_PX = 108


class FilmStrip(QWidget):
    inPointChanged = Signal(float)
    editFinished = Signal()

    def __init__(self, cache, parent=None):
        super().__init__(parent)
        self.cache = cache
        self.setMinimumHeight(FRAME_H + 14)
        self.setMaximumHeight(FRAME_H + 14)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)

        self.path = ""
        self.source_duration = 0.0
        self.in_point = 0.0
        self.needed = 0.0
        self._grab_offset = None

    def set_clip(self, path: str, source_duration: float, in_point: float, needed: float):
        self.path = path
        self.source_duration = max(0.0, source_duration)
        self.in_point = max(0.0, in_point)
        self.needed = max(0.0, needed)
        self.update()

    def clear(self):
        self.path = ""
        self.source_duration = 0.0
        self.update()

    # ------------------------------------------------------------ tegning

    def _x(self, seconds: float) -> float:
        if self.source_duration <= 0:
            return 0.0
        return seconds / self.source_duration * self.width()

    def _time(self, x: float) -> float:
        if self.width() <= 0:
            return 0.0
        return max(0.0, min(x / self.width() * self.source_duration, self.source_duration))

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101319"))
        if not self.path or self.source_duration <= 0:
            painter.setPen(QColor("#6d7684"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Ingen video valgt")
            painter.end()
            return

        width = self.width()
        count = max(1, min(round(width / CELL_PX), 14))
        frame_width = width / count
        for i in range(count):
            spot = min(self.source_duration * (i + 0.5) / count,
                       max(0.0, self.source_duration - 0.05))
            box = QRectF(i * frame_width, 0, frame_width, FRAME_H)
            image = self.cache.get(self.path, spot, FRAME_H)
            if image is None:
                image = self.cache.nearest(self.path, spot, FRAME_H)
            if image is None or image.isNull():
                painter.fillRect(box, QColor("#1a1f28"))
                continue
            keep = min(image.width(), box.width())
            source_rect = QRectF((image.width() - keep) / 2, 0, keep, image.height())
            target = box
            if keep < box.width():
                target = QRectF(box.left() + (box.width() - keep) / 2, 0, keep, FRAME_H)
            painter.drawPixmap(target, image, source_rect)

        # Det stykke der faktisk bruges står klart, resten dæmpes
        start = self._x(self.in_point)
        end = self._x(min(self.in_point + self.needed, self.source_duration))
        shade = QColor(10, 12, 18, 165)
        painter.fillRect(QRectF(0, 0, start, FRAME_H), shade)
        painter.fillRect(QRectF(end, 0, width - end, FRAME_H), shade)
        painter.setPen(QPen(QColor("#4fc3f7"), 2))
        painter.drawRect(QRectF(start + 1, 1, max(2.0, end - start - 2), FRAME_H - 2))

        footer = QRectF(0, FRAME_H, width, 14)
        painter.setPen(QColor("#8e9aab"))
        painter.drawText(footer, Qt.AlignLeft | Qt.AlignVCenter, " 0 s")
        painter.drawText(footer, Qt.AlignRight | Qt.AlignVCenter,
                         f"{self.source_duration:.1f} s ")
        painter.setPen(QColor("#4fc3f7"))
        painter.drawText(footer, Qt.AlignCenter,
                         f"bruger {self.in_point:.2f} – "
                         f"{min(self.in_point + self.needed, self.source_duration):.2f} s")
        painter.end()

    # ---------------------------------------------------------------- mus

    def mousePressEvent(self, event):  # noqa: N802
        if not self.path or event.button() != Qt.LeftButton:
            return
        x = event.position().x()
        start, end = self._x(self.in_point), self._x(self.in_point + self.needed)
        if start <= x <= end:
            self._grab_offset = self._time(x) - self.in_point  # grib og flyt
        else:
            self._grab_offset = 0.0
            self._emit(self._time(x))
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._grab_offset is None:
            return
        self._emit(self._time(event.position().x()) - self._grab_offset)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._grab_offset is not None:
            self._grab_offset = None
            self.setCursor(Qt.PointingHandCursor)
            self.editFinished.emit()

    def _emit(self, seconds: float):
        limit = max(0.0, self.source_duration - self.needed) if self.needed > 0 else 0.0
        if limit <= 0:
            limit = max(0.0, self.source_duration - 0.1)
        self.inPointChanged.emit(max(0.0, min(seconds, limit)))
