"""Waveform-visningen hvor man sætter og flytter klippunkterne."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from .media import format_time

BG = QColor("#181c24")
BAND_A = QColor("#232936")
BAND_B = QColor("#1d222c")
BAND_EMPTY = QColor("#3a2630")
WAVE = QColor("#4fc3f7")
WAVE_DIM = QColor("#2b6f8f")
CUT = QColor("#ff9800")
CUT_ACTIVE = QColor("#ffd166")
PLAYHEAD = QColor("#ff3b5c")
BEAT = QColor("#3f4a5a")
TEXT = QColor("#c9d3e0")
TEXT_DIM = QColor("#7a879a")

BAND_H = 22
STRIP_H = 66  # filmstrimlen med billeder fra videoerne
AXIS_H = 18
GRAB_PX = 7
CELL_PX = 104  # så bredt vil vi helst have hvert billede i strimlen


class WaveformView(QWidget):
    seekRequested = Signal(float)
    cutAdded = Signal(float)
    cutMoved = Signal(int, float)
    cutRemoved = Signal(int)
    segmentClicked = Signal(int)
    editFinished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(215)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self.project = None
        self.cache = None  # sættes af hovedvinduet (ThumbnailCache)
        self.show_strip = True
        self._levels: list[np.ndarray] = []
        self._level_res: list[float] = []
        self.duration = 0.0
        self.beats = np.zeros(0)
        self.show_beats = True
        self.position = 0.0
        self.selected_segment = -1

        self.view_start = 0.0
        self.px_per_sec = 0.0  # 0 = tilpas til vinduet
        self._drag_cut = -1
        self._hover_cut = -1
        self.follow_playhead = True

    # ------------------------------------------------------------------ data

    def set_analysis(self, envelope: np.ndarray, res: float, duration: float,
                     beats: np.ndarray | None = None) -> None:
        self.duration = max(0.0, duration)
        self.beats = beats if beats is not None else np.zeros(0)
        self._levels, self._level_res = [], []
        env = np.asarray(envelope, dtype=np.float32)
        current, current_res = env, float(res)
        while len(current) > 8:
            self._levels.append(current)
            self._level_res.append(current_res)
            usable = (len(current) // 2) * 2
            current = current[:usable].reshape(-1, 2).max(axis=1)
            current_res /= 2.0
        self.view_start = 0.0
        self.px_per_sec = 0.0
        self.update()

    def clear(self) -> None:
        self._levels, self._level_res = [], []
        self.duration = 0.0
        self.beats = np.zeros(0)
        self.position = 0.0
        self.update()

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        if self.follow_playhead and self.px_per_sec > 0:
            span = self.width() / self.px_per_sec
            if seconds < self.view_start or seconds > self.view_start + span * 0.88:
                self.view_start = max(0.0, seconds - span * 0.15)
        self.update()

    # ------------------------------------------------------------ koordinater

    def _pps(self) -> float:
        if self.px_per_sec > 0:
            return self.px_per_sec
        return self.width() / self.duration if self.duration > 0 else 1.0

    def time_to_x(self, seconds: float) -> float:
        return (seconds - self.view_start) * self._pps()

    def x_to_time(self, x: float) -> float:
        return self.view_start + x / self._pps()

    def set_zoom(self, px_per_sec: float, centre: float | None = None) -> None:
        fit = self.width() / self.duration if self.duration > 0 else 1.0
        px_per_sec = max(fit, min(px_per_sec, 600.0))
        if centre is None:
            centre = self.view_start + (self.width() / 2) / self._pps()
        self.px_per_sec = px_per_sec
        span = self.width() / self._pps()
        self.view_start = max(0.0, min(centre - span / 2, max(0.0, self.duration - span)))
        if abs(px_per_sec - fit) < 0.01:
            self.px_per_sec, self.view_start = 0.0, 0.0
        self.update()

    def zoom_level(self) -> float:
        fit = self.width() / self.duration if self.duration > 0 else 1.0
        return self._pps() / fit if fit else 1.0

    # ------------------------------------------------------------- tegning

    def paintEvent(self, event):  # noqa: N802 (Qt-navn)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        width, height = self.width(), self.height()
        painter.fillRect(self.rect(), BG)

        if self.duration <= 0:
            painter.setPen(TEXT_DIM)
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "Vælg et musiknummer for at komme i gang\n(Filer ▸ Åbn musik)")
            painter.end()
            return

        strip_h = STRIP_H if self.show_strip else 0
        wave_top = BAND_H + strip_h
        wave_bottom = height - AXIS_H
        wave_mid = (wave_top + wave_bottom) / 2
        wave_half = (wave_bottom - wave_top) / 2 - 2

        self._draw_segments(painter, width, wave_top, wave_bottom)
        if strip_h:
            self._draw_storyboard(painter, width, BAND_H, strip_h)
        if self.show_beats and len(self.beats):
            self._draw_beats(painter, width, wave_bottom)
        self._draw_wave(painter, width, wave_mid, wave_half)
        self._draw_axis(painter, width, height)
        self._draw_cuts(painter, height, wave_bottom)

        x = self.time_to_x(self.position)
        if -2 <= x <= width + 2:
            painter.setPen(QPen(PLAYHEAD, 1))
            painter.drawLine(int(x), 0, int(x), int(wave_bottom))
            painter.setBrush(QBrush(PLAYHEAD))
            painter.drawPolygon(QPolygonF([QPointF(x - 5, 0), QPointF(x + 5, 0), QPointF(x, 7)]))
        painter.end()

    def _draw_segments(self, painter, width, top, bottom):
        if self.project is None:
            return
        font = QFont(self.font())
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1))
        painter.setFont(font)
        for segment in self.project.segments():
            x0, x1 = self.time_to_x(segment.start), self.time_to_x(segment.end)
            if x1 < 0 or x0 > width:
                continue
            assignment = self.project.assignments[segment.index]
            if assignment.source is None:
                colour = BAND_EMPTY
            else:
                colour = BAND_A if segment.index % 2 == 0 else BAND_B
            rect = QRectF(x0, 0, max(1.0, x1 - x0), bottom)
            painter.fillRect(rect, colour)
            if segment.index == self.selected_segment:
                painter.setPen(QPen(QColor("#7fd4ff"), 1))
                painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

            label = f"{segment.index + 1}"
            if assignment.source is not None:
                label += "  " + self.project.sources[assignment.source].name
            painter.setPen(TEXT if assignment.source is not None else QColor("#e08aa0"))
            painter.drawText(QRectF(x0 + 4, 2, max(0.0, x1 - x0 - 8), BAND_H - 4),
                             Qt.AlignVCenter | Qt.AlignLeft, label)

    def _draw_storyboard(self, painter, width, top, height):
        """Tegner billeder fra videoerne hen over musikken, som et storyboard."""
        if self.project is None:
            return
        painter.fillRect(QRectF(0, top, width, height), QColor("#101319"))
        for segment in self.project.segments():
            x0, x1 = self.time_to_x(segment.start), self.time_to_x(segment.end)
            if x1 < 0 or x0 > width or x1 - x0 < 1:
                continue
            cell = QRectF(x0, top, x1 - x0, height)
            painter.save()
            painter.setClipRect(cell)
            self._draw_segment_frames(painter, segment, cell, height)
            painter.restore()

            painter.setPen(QPen(QColor("#0d1016"), 1))
            painter.drawLine(int(x0), top, int(x0), top + height)

    def _draw_segment_frames(self, painter, segment, cell, height):
        assignment = self.project.assignments[segment.index]
        if assignment.source is None or self.cache is None:
            painter.fillRect(cell, BAND_EMPTY)
            if cell.width() > 60:
                painter.setPen(QColor("#c98ba0"))
                painter.drawText(cell, Qt.AlignCenter, "ingen video")
            return

        source = self.project.sources[assignment.source]
        count = int(max(1, min(round(cell.width() / CELL_PX), 10)))
        shown = min(segment.duration, max(0.1, source.duration - assignment.in_point))
        frame_width = cell.width() / count

        for i in range(count):
            spot = assignment.in_point + shown * (i + 0.5) / count
            spot = min(spot, max(0.0, source.duration - 0.05))
            box = QRectF(cell.left() + i * frame_width, cell.top(), frame_width, height)
            image = self.cache.get(source.path, spot, int(height))
            if image is None:
                image = self.cache.nearest(source.path, spot, int(height))
            if image is None or image.isNull():
                painter.fillRect(box, QColor("#1a1f28"))
                continue
            # Fyld cellen ud: er billedet bredere, tages midten af det
            keep = min(image.width(), box.width())
            source_rect = QRectF((image.width() - keep) / 2, 0, keep, image.height())
            target = box
            if keep < box.width():  # stående video - centrér med sort omkring
                painter.fillRect(box, QColor("#101319"))
                target = QRectF(box.left() + (box.width() - keep) / 2, box.top(),
                                keep, height)
            painter.drawPixmap(target, image, source_rect)

    def _draw_beats(self, painter, width, bottom):
        painter.setPen(QPen(BEAT, 1))
        visible = self.beats[(self.beats >= self.view_start)
                             & (self.beats <= self.x_to_time(width))]
        if len(visible) > width / 3:  # for tætte til at vise noget
            return
        for beat in visible:
            x = int(self.time_to_x(float(beat)))
            painter.drawLine(x, int(bottom) - 8, x, int(bottom))

    def _pick_level(self, pps: float) -> tuple[np.ndarray, float]:
        for env, res in zip(self._levels, self._level_res):
            if res <= pps * 2.0:
                return env, res
        return self._levels[-1], self._level_res[-1]

    def _draw_wave(self, painter, width, mid, half):
        if not self._levels or half <= 0:
            return
        pps = self._pps()
        env, res = self._pick_level(pps)
        times = self.view_start + np.arange(width + 1) / pps
        idx = np.clip((times * res).astype(np.int64), 0, len(env) - 1)
        values = np.maximum(env[idx[:-1]], env[idx[1:]])
        heights = np.maximum(values * half, 0.6)

        painter.setPen(QPen(WAVE, 1))
        in_range = (times[:-1] >= 0) & (times[:-1] <= self.duration)
        lines = [QLineF(x, mid - heights[x], x, mid + heights[x])
                 for x in np.nonzero(in_range)[0]]
        painter.drawLines(lines)
        painter.setPen(QPen(WAVE_DIM, 1))
        painter.drawLine(0, int(mid), width, int(mid))

    def _draw_cuts(self, painter, height, bottom):
        if self.project is None:
            return
        for i, cut in enumerate(self.project.cuts):
            x = self.time_to_x(cut)
            if x < -6 or x > self.width() + 6:
                continue
            active = i in (self._drag_cut, self._hover_cut)
            colour = CUT_ACTIVE if active else CUT
            painter.setPen(QPen(colour, 2 if active else 1))
            painter.drawLine(int(x), 0, int(x), int(bottom))
            painter.setBrush(QBrush(colour))
            painter.setPen(Qt.NoPen)
            painter.drawRect(QRectF(x - 3, bottom - 12, 6, 12))

    def _draw_axis(self, painter, width, height):
        pps = self._pps()
        for step in (0.5, 1, 2, 5, 10, 15, 30, 60, 120):
            if step * pps >= 85:
                break
        painter.setPen(QPen(TEXT_DIM, 1))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        painter.setFont(font)
        y = height - AXIS_H
        first = int(self.view_start / step)
        t = first * step
        while t <= self.x_to_time(width):
            if t >= 0:
                x = self.time_to_x(t)
                painter.drawLine(int(x), int(y), int(x), int(y) + 4)
                painter.drawText(QRectF(x + 2, y + 3, 60, AXIS_H - 3),
                                 Qt.AlignLeft | Qt.AlignVCenter, format_time(t, with_ms=False))
            t += step

    # ---------------------------------------------------------------- mus

    def _cut_at(self, x: float) -> int:
        if self.project is None:
            return -1
        best, best_dist = -1, GRAB_PX
        for i, cut in enumerate(self.project.cuts):
            dist = abs(self.time_to_x(cut) - x)
            if dist <= best_dist:
                best, best_dist = i, dist
        return best

    def _segment_at(self, seconds: float) -> int:
        if self.project is None:
            return -1
        for segment in self.project.segments():
            if segment.start <= seconds < segment.end:
                return segment.index
        return self.project.segment_count - 1

    def mousePressEvent(self, event):  # noqa: N802
        if self.duration <= 0:
            return
        x = event.position().x()
        seconds = max(0.0, min(self.x_to_time(x), self.duration))
        cut = self._cut_at(x)
        if event.button() == Qt.RightButton:
            if cut >= 0:
                self.cutRemoved.emit(cut)
            return
        if event.button() != Qt.LeftButton:
            return
        if cut >= 0:
            self._drag_cut = cut
            self.setCursor(Qt.SizeHorCursor)
            return
        self.selected_segment = self._segment_at(seconds)
        self.segmentClicked.emit(self.selected_segment)
        self.seekRequested.emit(seconds)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self.duration <= 0:
            return
        x = event.position().x()
        if self._drag_cut >= 0:
            self.cutMoved.emit(self._drag_cut, max(0.0, min(self.x_to_time(x), self.duration)))
            return
        hover = self._cut_at(x)
        if hover != self._hover_cut:
            self._hover_cut = hover
            self.setCursor(Qt.SizeHorCursor if hover >= 0 else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._drag_cut >= 0:
            self._drag_cut = -1
            self.setCursor(Qt.ArrowCursor)
            self.editFinished.emit()
            self.update()

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if self.duration <= 0 or event.button() != Qt.LeftButton:
            return
        if self._cut_at(event.position().x()) >= 0:
            return
        self.cutAdded.emit(max(0.0, min(self.x_to_time(event.position().x()), self.duration)))

    def wheelEvent(self, event):  # noqa: N802
        if self.duration <= 0:
            return
        steps = event.angleDelta().y() / 120.0
        if event.modifiers() & Qt.ControlModifier:
            centre = self.x_to_time(event.position().x())
            self.set_zoom(self._pps() * (1.25 ** steps), centre)
        else:
            span = self.width() / self._pps()
            self.view_start = max(0.0, min(self.view_start - steps * span * 0.15,
                                           max(0.0, self.duration - span)))
            self.update()
