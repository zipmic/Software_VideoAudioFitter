"""Hovedvinduet: waveform, klipliste og forhåndsvisning."""

from __future__ import annotations

import copy
import os
import random
import re

import numpy as np
from PySide6.QtCore import QSize, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox, QPushButton, QSlider,
    QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import audio, media
from .dialogs import AutoCutDialog, ExportDialog, ProgressDialog, RenderThread
from .filmstrip import FilmStrip
from .media import format_time
from .project import EPS, FILL_FREEZE, FILL_LABELS, FILL_SLOW, Project
from .thumbnails import ThumbnailCache
from .waveform import WaveformView

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    MULTIMEDIA = True
except ImportError:  # pragma: no cover - afhænger af installationen
    MULTIMEDIA = False

STATUS_COLOURS = {
    "ok": QColor("#5bbf6a"),
    "short": QColor("#e0a458"),
    "empty": QColor("#e08aa0"),
}


def natural_key(path: str):
    """Sorterer 'klip2' før 'klip10', som man forventer i en filliste."""
    name = os.path.basename(path).lower()
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", name)]


class AnalysisThread(QThread):
    """Afkoder musikken og finder beatet uden at låse programmet."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, duration: float, parent=None):
        super().__init__(parent)
        self.path, self.duration = path, duration

    def run(self):
        try:
            self.done.emit(audio.analyse(self.path, self.duration))
        except Exception as error:
            self.failed.emit(str(error))


class PreviewImage(QLabel):
    """Viser et enkeltbillede fra videoen og holder det skaleret til panelet."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._image = QPixmap()
        self._text = text
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background:#101319; color:#7a879a;")
        self.setMinimumHeight(200)

    def set_image(self, pixmap: QPixmap):
        self._image = pixmap
        self._rescale()

    def show_text(self, text: str):
        self._image = QPixmap()
        self._text = text
        self.setPixmap(QPixmap())
        self.setText(text)

    def _rescale(self):
        if self._image.isNull():
            return
        self.setText("")
        self.setPixmap(self._image.scaled(self.size(), Qt.KeepAspectRatio,
                                          Qt.SmoothTransformation))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._rescale()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VideoAudioFitter")
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self.project = Project()
        self.analysis = None
        self._undo: list[tuple] = []
        self._updating = False
        self._dirty = False
        self._analysis_thread = None
        self._render_thread = None
        self._pending_seek = None

        self._icons_set: set[int] = set()
        self.thumbs = ThumbnailCache(self)
        self.thumbs.updated.connect(self._thumbnails_arrived)
        self._build_players()
        self._build_ui()
        self._build_menu()
        self._update_all()

    # ------------------------------------------------------------- opsætning

    def _build_players(self):
        self.music = None
        self.video_player = None
        if not MULTIMEDIA:
            return
        self.music_output = QAudioOutput()
        self.music = QMediaPlayer()
        self.music.setAudioOutput(self.music_output)

        self.video_output = QAudioOutput()
        self.video_output.setMuted(True)
        self.video_player = QMediaPlayer()
        self.video_player.setAudioOutput(self.video_output)
        self.video_player.mediaStatusChanged.connect(self._video_status)

        self.tick = QTimer(self)
        self.tick.setInterval(33)
        self.tick.timeout.connect(self._on_tick)
        self.tick.start()

        self.preview_stop = QTimer(self)
        self.preview_stop.setSingleShot(True)
        self.preview_stop.timeout.connect(self.stop_playback)

    def _build_ui(self):
        self.waveform = WaveformView()
        self.waveform.project = self.project
        self.waveform.cache = self.thumbs
        self.waveform.seekRequested.connect(self.seek)
        self.waveform.cutAdded.connect(self.add_cut_at)
        self.waveform.cutMoved.connect(self._cut_dragged)
        self.waveform.cutRemoved.connect(self.remove_cut)
        self.waveform.segmentClicked.connect(self.select_segment)
        self.waveform.editFinished.connect(self._update_all)

        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(8, 8, 8, 4)
        top_layout.addWidget(self.waveform, 1)
        top_layout.addLayout(self._build_transport())

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["#", "Starter", "Længde", "Video", "Start i video", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setIconSize(QSize(62, self.ICON_H))
        self.table.verticalHeader().setDefaultSectionSize(self.ICON_H + 10)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._table_selection)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(8, 4, 4, 8)
        left_layout.addWidget(QLabel("<b>Klip i musikken</b> — vælg en video til hvert klip"))
        left_layout.addWidget(self.table, 1)
        left_layout.addLayout(self._build_assign_buttons())

        bottom = QSplitter(Qt.Horizontal)
        bottom.addWidget(left)
        bottom.addWidget(self._build_preview())
        bottom.setStretchFactor(0, 3)
        bottom.setStretchFactor(1, 2)

        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(top)
        splitter.addWidget(bottom)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        self.setCentralWidget(splitter)

        self.status = self.statusBar()
        self.status.showMessage("Start med at åbne et musiknummer (Ctrl+O)")

    def _build_transport(self):
        row = QHBoxLayout()
        self.play_button = QPushButton("▶  Afspil")
        self.play_button.setFocusPolicy(Qt.NoFocus)
        self.play_button.clicked.connect(self.toggle_play)

        stop = QPushButton("⏮")
        stop.setFixedWidth(40)
        stop.setFocusPolicy(Qt.NoFocus)
        stop.setToolTip("Tilbage til start")
        stop.clicked.connect(lambda: self.seek(self.project.music_start))

        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setMinimumWidth(120)

        cut_button = QPushButton("✂  Sæt klip her   (M)")
        cut_button.setFocusPolicy(Qt.NoFocus)
        cut_button.clicked.connect(self.add_cut_at_playhead)

        remove_button = QPushButton("Fjern klip   (Delete)")
        remove_button.setFocusPolicy(Qt.NoFocus)
        remove_button.clicked.connect(self.remove_cut_at_playhead)

        auto_button = QPushButton("Automatisk…")
        auto_button.setFocusPolicy(Qt.NoFocus)
        auto_button.clicked.connect(self.auto_cuts)

        self.snap = QCheckBox("Ryk til beat")
        self.snap.setChecked(True)
        self.snap.setFocusPolicy(Qt.NoFocus)

        self.show_frames = QCheckBox("Vis videobilleder")
        self.show_frames.setChecked(True)
        self.show_frames.setFocusPolicy(Qt.NoFocus)
        self.show_frames.setToolTip("Vis billeder fra videoerne hen over musikken")
        self.show_frames.toggled.connect(self._toggle_strip)

        self.follow = QCheckBox("Følg afspilning")
        self.follow.setChecked(True)
        self.follow.setFocusPolicy(Qt.NoFocus)
        self.follow.toggled.connect(lambda on: setattr(self.waveform, "follow_playhead", on))

        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(0, 100)
        self.zoom.setFixedWidth(120)
        self.zoom.setFocusPolicy(Qt.NoFocus)
        self.zoom.valueChanged.connect(self._zoom_changed)

        for widget in (self.play_button, stop, self.time_label, cut_button, remove_button,
                       auto_button, self.snap):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.show_frames)
        row.addWidget(self.follow)
        row.addWidget(QLabel("Zoom"))
        row.addWidget(self.zoom)
        return row

    def _build_assign_buttons(self):
        row = QHBoxLayout()
        for text, tip, slot in (
            ("Fordel videoer", "Læg de valgte videoer ud på klippene i rækkefølge", self.auto_assign),
            ("Bland", "Bland rækkefølgen tilfældigt", self.shuffle),
            ("▲", "Flyt videoen et klip op", lambda: self.move_assignment(-1)),
            ("▼", "Flyt videoen et klip ned", lambda: self.move_assignment(1)),
            ("Ryd", "Fjern alle videoer fra klippene", self.clear_assignments),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(slot)
            if text in ("▲", "▼"):
                button.setFixedWidth(36)
            row.addWidget(button)
        row.addStretch(1)
        return row

    def _build_preview(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 8, 8)

        self.preview_stack = QStackedWidget()
        self.thumb_label = PreviewImage("Vælg et klip i listen")
        self.preview_stack.addWidget(self.thumb_label)
        if MULTIMEDIA:
            self.video_widget = QVideoWidget()
            self.video_player.setVideoOutput(self.video_widget)
            self.preview_stack.addWidget(self.video_widget)

        self.clip_label = QLabel("—")
        self.clip_label.setWordWrap(True)

        self.in_slider = QSlider(Qt.Horizontal)
        self.in_slider.setRange(0, 1000)
        self.in_slider.setFocusPolicy(Qt.NoFocus)
        self.in_slider.valueChanged.connect(self._in_slider_changed)

        self.in_spin = QDoubleSpinBox()
        self.in_spin.setDecimals(2)
        self.in_spin.setSuffix(" sek.")
        self.in_spin.setSingleStep(0.25)
        self.in_spin.valueChanged.connect(self._in_spin_changed)

        centre = QPushButton("Midt i videoen")
        centre.setFocusPolicy(Qt.NoFocus)
        centre.clicked.connect(self.centre_in_point)

        self.strip = FilmStrip(self.thumbs)
        self.strip.inPointChanged.connect(self._strip_moved)
        self.strip.editFinished.connect(self._update_preview)

        slider_row = QHBoxLayout()
        slider_row.addWidget(QLabel("Start i videoen:"))
        slider_row.addWidget(self.in_slider, 1)
        slider_row.addWidget(self.in_spin)
        slider_row.addWidget(centre)

        self.fill_combo = QComboBox()
        for key in (FILL_SLOW, FILL_FREEZE):
            self.fill_combo.addItem(FILL_LABELS[key], key)
        self.fill_combo.currentIndexChanged.connect(self._fill_changed)

        preview_button = QPushButton("▶  Afspil dette klip med musikken")
        preview_button.setFocusPolicy(Qt.NoFocus)
        preview_button.clicked.connect(self.play_segment)

        change = QPushButton("Skift video…")
        change.setFocusPolicy(Qt.NoFocus)
        change.clicked.connect(self.change_video)

        clear = QPushButton("Fjern video")
        clear.setFocusPolicy(Qt.NoFocus)
        clear.clicked.connect(lambda: self.set_source(self.current_segment(), None))

        fill_row = QHBoxLayout()
        fill_row.addWidget(QLabel("Hvis videoen er for kort:"))
        fill_row.addWidget(self.fill_combo, 1)

        button_row = QHBoxLayout()
        button_row.addWidget(change)
        button_row.addWidget(clear)

        layout.addWidget(self.preview_stack, 1)
        layout.addWidget(self.clip_label)
        layout.addWidget(QLabel("Hele videoen — det lyse felt er det du bruger:"))
        layout.addWidget(self.strip)
        layout.addLayout(slider_row)
        layout.addLayout(fill_row)
        layout.addWidget(preview_button)
        layout.addLayout(button_row)
        return panel

    def _build_menu(self):
        bar = self.menuBar()

        files = bar.addMenu("&Filer")
        self._action(files, "Åbn musik…", "Ctrl+O", self.open_music)
        self._action(files, "Tilføj videoer…", "Ctrl+I", self.add_videos)
        files.addSeparator()
        self._action(files, "Åbn projekt…", "Ctrl+Shift+O", self.open_project)
        self._action(files, "Gem projekt", "Ctrl+S", self.save_project)
        self._action(files, "Gem projekt som…", "Ctrl+Shift+S", lambda: self.save_project(True))
        files.addSeparator()
        self._action(files, "Eksportér færdig video…", "Ctrl+E", self.export)
        files.addSeparator()
        self._action(files, "Afslut", "Ctrl+Q", self.close)

        edit = bar.addMenu("&Redigér")
        self._action(edit, "Fortryd", "Ctrl+Z", self.undo)
        edit.addSeparator()
        self._action(edit, "Sæt klip her", "M", self.add_cut_at_playhead)
        self._action(edit, "Fjern nærmeste klip", "Delete", self.remove_cut_at_playhead)
        self._action(edit, "Klippunkter automatisk…", "Ctrl+B", self.auto_cuts)
        self._action(edit, "Fjern alle klippunkter", None, self.clear_cuts)
        edit.addSeparator()
        self._action(edit, "Lad musikken starte her", "Ctrl+[", self.set_music_start)
        self._action(edit, "Lad musikken slutte her", "Ctrl+]", self.set_music_end)
        self._action(edit, "Brug hele nummeret igen", None, self.reset_range)

        play = bar.addMenu("&Afspil")
        self._action(play, "Afspil / pause", "Space", self.toggle_play)
        self._action(play, "Afspil valgte klip med musikken", "Ctrl+Space", self.play_segment)
        self._action(play, "5 sek. tilbage", "Left", lambda: self.nudge(-5))
        self._action(play, "5 sek. frem", "Right", lambda: self.nudge(5))
        self._action(play, "Forrige klippunkt", "Ctrl+Left", lambda: self.jump_cut(-1))
        self._action(play, "Næste klippunkt", "Ctrl+Right", lambda: self.jump_cut(1))

        help_menu = bar.addMenu("&Hjælp")
        self._action(help_menu, "Sådan gør du", "F1", self.show_help)

        # Enter gør det samme som M, men står ikke i menuen to gange
        enter = QAction(self)
        enter.setShortcut(QKeySequence("Return"))
        enter.triggered.connect(self.add_cut_at_playhead)
        self.addAction(enter)

    def _action(self, menu, text, shortcut, slot):
        """Genvejene gælder kun hovedvinduet, så man frit kan skrive i dialoger."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    # ------------------------------------------------------------ filer ind

    def open_music(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Vælg musik", "",
            "Lyd (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.wma);;Alle filer (*.*)")
        if path:
            self.load_music(path)

    def load_music(self, path: str):
        try:
            info = media.probe(path)
        except media.FFmpegMissing as error:
            QMessageBox.critical(self, "ffmpeg mangler", str(error))
            return
        if info.duration <= 0:
            QMessageBox.warning(self, "Kunne ikke læse filen",
                                "Der blev ikke fundet nogen lyd i filen.")
            return

        self.stop_playback()
        self.project.set_audio(path, info.duration)
        self._undo.clear()
        self.waveform.clear()
        if self.music:
            self.music.setSource(QUrl.fromLocalFile(os.path.abspath(path)))
        self.setWindowTitle(f"VideoAudioFitter — {os.path.basename(path)}")
        self.status.showMessage("Analyserer musikken…")

        self._analysis_thread = AnalysisThread(path, info.duration, self)
        self._analysis_thread.done.connect(self._analysis_done)
        self._analysis_thread.failed.connect(self._analysis_failed)
        self._analysis_thread.start()
        self._update_all()

    def _analysis_done(self, result):
        self.analysis = result
        self.waveform.set_analysis(result.envelope, result.envelope_res,
                                   result.duration, result.beats)
        bpm = f"{result.bpm:.0f} BPM" if result.bpm else "ukendt tempo"
        self.status.showMessage(
            f"Klar — {format_time(result.duration, False)}, {bpm}. "
            "Afspil med mellemrumstasten og tryk M hvor der skal klippes.")
        self._update_all()

    def _analysis_failed(self, message: str):
        self.status.showMessage("Kunne ikke analysere lyden")
        QMessageBox.warning(self, "Fejl i lydanalysen", message)

    def add_videos(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Vælg videoer", "",
            "Video (*.mp4 *.mov *.m4v *.avi *.mkv *.mts *.m2ts *.webm *.wmv);;Alle filer (*.*)")
        if paths:
            self.load_videos(paths)

    def load_videos(self, paths: list[str]):
        self.push_undo()
        bad = []
        added = 0
        for path in sorted(paths, key=natural_key):
            try:
                self.project.add_sources([path])
                if self.project.sources[-1].duration <= 0:
                    self.project.sources.pop()
                    bad.append(os.path.basename(path))
                else:
                    added += 1
            except Exception:
                bad.append(os.path.basename(path))
        placed = self.project.auto_assign(only_empty=True)
        self._dirty = True
        self._update_all()
        message = f"{added} video(er) tilføjet, {placed} lagt ind i klippene"
        if bad:
            message += f" — kunne ikke læse: {', '.join(bad[:3])}"
        self.status.showMessage(message)

    # --------------------------------------------------------------- klip

    def push_undo(self):
        self._undo.append(copy.deepcopy((self.project.cuts, self.project.assignments,
                                         self.project.music_start, self.project.music_end)))
        del self._undo[:-60]

    def undo(self):
        if not self._undo:
            self.status.showMessage("Der er ikke mere at fortryde")
            return
        cuts, assignments, start, end = self._undo.pop()
        self.project.cuts = cuts
        self.project.assignments = assignments
        self.project.music_start, self.project.music_end = start, end
        self._dirty = True
        self._update_all()

    def _snap(self, seconds: float) -> float:
        if self.snap.isChecked() and self.analysis is not None:
            return audio.snap_to_beat(seconds, self.analysis.beats)
        return seconds

    def add_cut_at(self, seconds: float):
        if self.project.audio_duration <= 0:
            return
        self.push_undo()
        index = self.project.add_cut(self._snap(seconds))
        if index is None:
            self._undo.pop()
            self.status.showMessage("Der er allerede et klippunkt lige der")
            return
        self._dirty = True
        self._update_all()
        self.status.showMessage(f"Klippunkt sat — nu {self.project.segment_count} klip")

    def add_cut_at_playhead(self):
        self.add_cut_at(self.position())

    def remove_cut(self, index: int):
        self.push_undo()
        self.project.remove_cut(index)
        self._dirty = True
        self._update_all()

    def remove_cut_at_playhead(self):
        index = self.project.nearest_cut(self.position(), max_distance=1e9)
        if index is None:
            return
        self.remove_cut(index)

    def _cut_dragged(self, index: int, seconds: float):
        if self.project.move_cut(index, self._snap(seconds)):
            self.project.fit_all_in_points()
            self._dirty = True
            self.waveform.update()
            self._refresh_table_values()

    def clear_cuts(self):
        if not self.project.cuts:
            return
        self.push_undo()
        self.project.set_cuts([])
        self._dirty = True
        self._update_all()

    def auto_cuts(self):
        if self.project.audio_duration <= 0:
            QMessageBox.information(self, "Ingen musik", "Åbn et musiknummer først.")
            return
        bpm = self.analysis.bpm if self.analysis else 0.0
        beats = self.analysis.beats if self.analysis else np.zeros(0)
        dialog = AutoCutDialog(self.project, bpm, beats, self)
        if dialog.exec() != AutoCutDialog.Accepted:
            return
        self.push_undo()
        self.project.set_cuts(dialog.cuts())
        self.project.auto_assign(only_empty=True)
        self._dirty = True
        self._update_all()
        self.status.showMessage(f"{self.project.segment_count} klip klar")

    def set_music_start(self):
        self.push_undo()
        self.project.set_range(self.position(), self.project.music_end)
        self._dirty = True
        self._update_all()

    def set_music_end(self):
        self.push_undo()
        self.project.set_range(self.project.music_start, self.position())
        self._dirty = True
        self._update_all()

    def reset_range(self):
        self.push_undo()
        self.project.set_range(0.0, self.project.audio_duration)
        self._dirty = True
        self._update_all()

    # ---------------------------------------------------------- tildelinger

    def current_segment(self) -> int:
        row = self.table.currentRow()
        if 0 <= row < self.project.segment_count:
            return row
        return -1

    def select_segment(self, index: int):
        if 0 <= index < self.table.rowCount() and index != self.table.currentRow():
            self.table.selectRow(index)

    def _table_selection(self):
        index = self.current_segment()
        self.waveform.selected_segment = index
        self.waveform.update()
        self._update_preview()

    def set_source(self, segment: int, source: int | None):
        if segment < 0:
            return
        self.push_undo()
        self.project.assign(segment, source)
        self._dirty = True
        self._update_all()

    def auto_assign(self):
        self.push_undo()
        placed = self.project.auto_assign(only_empty=True)
        self._dirty = True
        self._update_all()
        self.status.showMessage(f"{placed} video(er) fordelt")

    def clear_assignments(self):
        self.push_undo()
        for assignment in self.project.assignments:
            assignment.source = None
            assignment.in_point = 0.0
        self._dirty = True
        self._update_all()

    def shuffle(self):
        self.push_undo()
        used = [a for a in self.project.assignments if a.source is not None]
        random.shuffle(used)
        empty = [a for a in self.project.assignments if a.source is None]
        self.project.assignments = used + empty
        self.project._resize_assignments()
        self.project.fit_all_in_points()
        self._dirty = True
        self._update_all()

    def move_assignment(self, direction: int):
        row = self.current_segment()
        target = row + direction
        if row < 0 or not 0 <= target < self.project.segment_count:
            return
        self.push_undo()
        self.project.swap(row, target)
        self._dirty = True
        self._update_all()
        self.table.selectRow(target)

    def change_video(self):
        segment = self.current_segment()
        if segment < 0:
            QMessageBox.information(self, "Vælg et klip", "Vælg først et klip i listen.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Vælg video", "",
            "Video (*.mp4 *.mov *.m4v *.avi *.mkv *.mts *.m2ts *.webm *.wmv);;Alle filer (*.*)")
        if not path:
            return
        existing = next((i for i, s in enumerate(self.project.sources)
                         if os.path.normcase(s.path) == os.path.normcase(path)), None)
        self.push_undo()
        if existing is None:
            existing = self.project.add_sources([path])[0]
        self.project.assign(segment, existing)
        self._dirty = True
        self._update_all()

    # --------------------------------------------------------- start i video

    def _in_slider_changed(self, value: int):
        if self._updating:
            return
        segment = self.current_segment()
        if segment < 0 or self.project.assignments[segment].source is None:
            return
        limit = self.project.in_point_limit(segment)
        self._set_in_point(segment, limit * value / 1000.0)

    def _in_spin_changed(self, value: float):
        if self._updating:
            return
        segment = self.current_segment()
        if segment >= 0:
            self._set_in_point(segment, value)

    def _strip_moved(self, seconds: float):
        """Brugeren trak i filmstrimlen for at vælge et andet sted i videoen."""
        segment = self.current_segment()
        if segment >= 0 and not self._updating:
            self._set_in_point(segment, seconds)

    def _set_in_point(self, segment: int, seconds: float):
        assignment = self.project.assignments[segment]
        assignment.in_point = max(0.0, seconds)
        self.project.fit_in_point(segment)
        self._dirty = True
        self._updating = True
        limit = self.project.in_point_limit(segment)
        self.in_spin.setValue(assignment.in_point)
        self.in_slider.setValue(int(assignment.in_point / limit * 1000) if limit > 0 else 0)
        self._updating = False
        self._refresh_table_values()
        self.strip.in_point = assignment.in_point
        self.strip.update()
        self._request_thumb()

    def centre_in_point(self):
        segment = self.current_segment()
        if segment < 0:
            return
        self.project.center_in_point(segment)
        self._dirty = True
        self._update_preview()
        self._refresh_table_values()

    def _fill_changed(self, index: int):
        if self._updating:
            return
        segment = self.current_segment()
        if segment >= 0:
            self.project.assignments[segment].fill = self.fill_combo.itemData(index)
            self._dirty = True
            self._refresh_table_values()

    PREVIEW_H = 320  # højden på det store billede vi henter fra videoen

    def _request_thumb(self):
        """Hent billedet der hvor klippet starter, til det store felt."""
        segment = self.current_segment()
        if segment < 0:
            return
        assignment = self.project.assignments[segment]
        if assignment.source is None:
            return
        source = self.project.sources[assignment.source]
        image = self.thumbs.get(source.path, assignment.in_point, self.PREVIEW_H)
        if image is None:
            image = self.thumbs.nearest(source.path, assignment.in_point, self.PREVIEW_H)
        if image is not None and not image.isNull():
            self.thumb_label.set_image(image)

    def _thumbnails_arrived(self):
        """Nye billeder er hentet - vis dem alle de steder de bruges."""
        self.waveform.update()
        self.strip.update()
        self._request_thumb()
        self._refresh_table_icons()

    ICON_H = 34  # højden på de små billeder i kliplisten

    def _source_icon(self, index: int) -> QIcon:
        """Et billede der viser hvad videoen indeholder - taget lidt inde i den."""
        source = self.project.sources[index]
        image = self.thumbs.get(source.path, min(source.duration * 0.15, 5.0), self.ICON_H)
        return QIcon(image) if image is not None and not image.isNull() else QIcon()

    def _refresh_table_icons(self):
        """Sætter billederne i listen efterhånden som de bliver hentet."""
        if self._updating:
            return
        missing = [i for i in range(len(self.project.sources)) if i not in self._icons_set]
        if not missing:
            return
        found = []
        for index in missing:
            icon = self._source_icon(index)
            if not icon.isNull():
                found.append((index, icon))
        if not found:
            return
        self._updating = True
        count = len(self.project.sources) + 1
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 3)
            if combo is None or combo.count() != count:
                continue
            for index, icon in found:
                combo.setItemIcon(index + 1, icon)
        self._icons_set.update(index for index, _ in found)
        self._updating = False

    # ------------------------------------------------------------ afspilning

    def position(self) -> float:
        if self.music and self.music.source().isValid():
            return self.music.position() / 1000.0
        return self.waveform.position

    def seek(self, seconds: float):
        seconds = max(0.0, min(seconds, self.project.audio_duration))
        if self.music:
            self.music.setPosition(int(seconds * 1000))
        self.waveform.set_position(seconds)
        self._update_time_label()

    def nudge(self, seconds: float):
        self.seek(self.position() + seconds)

    def jump_cut(self, direction: int):
        now = self.position()
        edges = [self.project.music_start] + sorted(self.project.cuts) + [self.project.music_end]
        if direction < 0:
            targets = [e for e in edges if e < now - 0.05]
            self.seek(targets[-1] if targets else self.project.music_start)
        else:
            targets = [e for e in edges if e > now + 0.05]
            self.seek(targets[0] if targets else self.project.music_end)

    def toggle_play(self):
        if not self.music:
            QMessageBox.information(
                self, "Ingen afspilning",
                "Lydafspilning er ikke tilgængelig i denne installation, "
                "men du kan stadig sætte klippunkter og eksportere.")
            return
        if not self.music.source().isValid():
            return
        if self.music.playbackState() == QMediaPlayer.PlayingState:
            self.stop_playback()
        else:
            self.preview_stop.stop()
            self.music.play()
            self.play_button.setText("⏸  Pause")

    def stop_playback(self):
        if not self.music:
            return
        self.preview_stop.stop()
        self.music.pause()
        if self.video_player:
            self.video_player.pause()
            self.video_player.setPlaybackRate(1.0)
        self.play_button.setText("▶  Afspil")
        self.preview_stack.setCurrentWidget(self.thumb_label)

    def play_segment(self):
        segment_index = self.current_segment()
        if segment_index < 0 or not self.music:
            return
        segment = self.project.segments()[segment_index]
        assignment = self.project.assignments[segment_index]
        self.stop_playback()
        self.music.setPosition(int(segment.start * 1000))

        if assignment.source is not None and self.video_player:
            source = self.project.sources[assignment.source]
            available = max(0.05, source.duration - assignment.in_point)
            rate = 1.0
            if available < segment.duration - EPS and assignment.fill == FILL_SLOW:
                rate = available / segment.duration
            self.preview_stack.setCurrentWidget(self.video_widget)
            url = QUrl.fromLocalFile(os.path.abspath(source.path))
            self._pending_seek = (assignment.in_point, rate)
            if self.video_player.source() == url:
                self._start_video()
            else:
                self.video_player.setSource(url)

        self.music.play()
        self.play_button.setText("⏸  Pause")
        self.preview_stop.start(int(segment.duration * 1000))

    def _video_status(self, status):
        if not MULTIMEDIA:
            return
        loaded = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
        if status in loaded and self._pending_seek is not None:
            self._start_video()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._pending_seek = None
            self.preview_stack.setCurrentWidget(self.thumb_label)
            self.status.showMessage(
                "Windows kan ikke afspille denne video direkte — "
                "billedet vises stadig, og eksporten virker.")

    def _start_video(self):
        if self._pending_seek is None:
            return
        in_point, rate = self._pending_seek
        self._pending_seek = None
        self.video_player.setPosition(int(in_point * 1000))
        self.video_player.setPlaybackRate(rate)
        self.video_player.play()

    def _on_tick(self):
        if not self.music:
            return
        playing = self.music.playbackState() == QMediaPlayer.PlayingState
        if playing:
            seconds = self.music.position() / 1000.0
            if seconds >= self.project.music_end - 0.02 and self.project.music_end > 0:
                self.stop_playback()
                self.seek(self.project.music_start)
                return
            self.waveform.set_position(seconds)
            self._update_time_label()

    def _update_time_label(self):
        self.time_label.setText(
            f"{format_time(self.position(), False)} / "
            f"{format_time(self.project.audio_duration, False)}")

    def _toggle_strip(self, shown: bool):
        self.waveform.show_strip = shown
        self.waveform.update()

    def _zoom_changed(self, value: int):
        if self.project.audio_duration <= 0:
            return
        fit = self.waveform.width() / self.project.audio_duration
        self.waveform.set_zoom(fit * (1.06 ** value), self.position())

    # ------------------------------------------------------------ opdatering

    def _update_all(self):
        self.waveform.project = self.project
        self.waveform.update()
        self._refresh_table()
        self._update_preview()
        self._update_status()
        self._update_time_label()

    def _refresh_table(self):
        self._updating = True
        current = self.table.currentRow()
        segments = self.project.segments()
        self.table.setRowCount(len(segments))
        names = ["— ingen video —"] + [s.name for s in self.project.sources]
        for segment in segments:
            row = segment.index
            assignment = self.project.assignments[row]
            self._set_cell(row, 0, str(row + 1))
            self._set_cell(row, 1, format_time(segment.start))
            self._set_cell(row, 2, f"{segment.duration:.2f} s")

            combo = self.table.cellWidget(row, 3)
            if combo is None:
                combo = QComboBox()
                combo.setFocusPolicy(Qt.StrongFocus)
                combo.currentIndexChanged.connect(
                    lambda index, r=row: self._combo_changed(r, index))
                self.table.setCellWidget(row, 3, combo)
            combo.blockSignals(True)
            if [combo.itemText(i) for i in range(combo.count())] != names:
                combo.clear()
                combo.addItem(names[0])
                self._icons_set.clear()
                for i, name in enumerate(names[1:]):
                    combo.addItem(self._source_icon(i), name)
            combo.setCurrentIndex(0 if assignment.source is None else assignment.source + 1)
            combo.blockSignals(False)

            self._set_cell(row, 4, f"{assignment.in_point:.2f} s"
                           if assignment.source is not None else "—")
            state, text = self.project.segment_status(row)
            item = self._set_cell(row, 5, text)
            item.setForeground(STATUS_COLOURS[state])
            item.setToolTip(text)
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(1)
        self.table.resizeColumnToContents(2)
        self.table.resizeColumnToContents(4)
        if 0 <= current < self.table.rowCount():
            self.table.selectRow(current)
        elif self.table.rowCount():
            self.table.selectRow(0)
        self._updating = False

    def _refresh_table_values(self):
        """Hurtig opdatering uden at bygge hele tabellen om."""
        self._updating = True
        for segment in self.project.segments():
            row = segment.index
            if row >= self.table.rowCount():
                break
            assignment = self.project.assignments[row]
            self._set_cell(row, 1, format_time(segment.start))
            self._set_cell(row, 2, f"{segment.duration:.2f} s")
            self._set_cell(row, 4, f"{assignment.in_point:.2f} s"
                           if assignment.source is not None else "—")
            state, text = self.project.segment_status(row)
            item = self._set_cell(row, 5, text)
            item.setForeground(STATUS_COLOURS[state])
        self._updating = False
        self._update_status()

    def _set_cell(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = self.table.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, column, item)
        item.setText(text)
        return item

    def _combo_changed(self, row: int, index: int):
        if self._updating:
            return
        self.set_source(row, None if index == 0 else index - 1)

    def _update_preview(self):
        segment_index = self.current_segment()
        self._updating = True
        if segment_index < 0:
            self.clip_label.setText("—")
            self.in_slider.setEnabled(False)
            self.in_spin.setEnabled(False)
            self.thumb_label.show_text("Vælg et klip i listen")
            self.strip.clear()
            self._updating = False
            return

        segment = self.project.segments()[segment_index]
        assignment = self.project.assignments[segment_index]
        if assignment.source is None:
            self.clip_label.setText(
                f"<b>Klip {segment_index + 1}</b> — {segment.duration:.2f} s. "
                "Ingen video valgt endnu.")
            self.in_slider.setEnabled(False)
            self.in_spin.setEnabled(False)
            self.thumb_label.show_text("Ingen video valgt")
            self.strip.clear()
        else:
            source = self.project.sources[assignment.source]
            limit = self.project.in_point_limit(segment_index)
            state, text = self.project.segment_status(segment_index)
            self.clip_label.setText(
                f"<b>Klip {segment_index + 1}</b> — musikken varer {segment.duration:.2f} s<br>"
                f"{source.name} ({source.duration:.2f} s) — {text}")
            self.in_slider.setEnabled(limit > 0)
            self.in_spin.setEnabled(True)
            self.in_spin.setRange(0.0, limit)
            self.in_spin.setValue(assignment.in_point)
            self.in_slider.setValue(
                int(assignment.in_point / limit * 1000) if limit > 0 else 0)
            index = self.fill_combo.findData(assignment.fill)
            self.fill_combo.setCurrentIndex(max(0, index))
            self.fill_combo.setEnabled(state == "short")
            self.strip.set_clip(source.path, source.duration,
                                assignment.in_point, segment.duration)
            self._request_thumb()
        self._updating = False

    def _update_status(self):
        if self.project.audio_duration <= 0:
            return
        problems = sum(1 for i in range(self.project.segment_count)
                       if self.project.segment_status(i)[0] != "ok")
        used = sum(1 for a in self.project.assignments if a.source is not None)
        text = (f"{self.project.segment_count} klip · {used} videoer lagt ind · "
                f"{format_time(self.project.total_duration, False)} musik")
        if problems:
            text += f" · {problems} klip mangler noget"
        self.status.showMessage(text)

    # ------------------------------------------------------- gem / eksport

    def save_project(self, ask: bool = False):
        path = self.project.file_path
        if ask or not path:
            base = os.path.splitext(os.path.basename(self.project.audio_path or "projekt"))[0]
            path, _ = QFileDialog.getSaveFileName(
                self, "Gem projekt", f"{base}.vafit", "VideoAudioFitter (*.vafit)")
            if not path:
                return
            if not path.lower().endswith(".vafit"):
                path += ".vafit"
        self.project.save(path)
        self._dirty = False
        self.status.showMessage(f"Gemt: {path}")

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Åbn projekt", "", "VideoAudioFitter (*.vafit);;Alle filer (*.*)")
        if path:
            self.load_project(path)

    def load_project(self, path: str):
        try:
            project = Project.load(path)
        except Exception as error:
            QMessageBox.critical(self, "Kunne ikke åbne projektet", str(error))
            return
        missing = project.missing_files()
        if missing:
            QMessageBox.warning(
                self, "Filer mangler",
                "Disse filer blev ikke fundet — flyt dem tilbage eller vælg dem igen:\n\n"
                + "\n".join(missing[:8]))
        self.stop_playback()
        self.project = project
        self._undo.clear()
        self.waveform.project = project
        if self.music and project.audio_path:
            self.music.setSource(QUrl.fromLocalFile(os.path.abspath(project.audio_path)))
        if project.audio_path and os.path.isfile(project.audio_path):
            self._analysis_thread = AnalysisThread(project.audio_path,
                                                   project.audio_duration, self)
            self._analysis_thread.done.connect(self._analysis_done)
            self._analysis_thread.failed.connect(self._analysis_failed)
            self._analysis_thread.start()
        self.setWindowTitle(f"VideoAudioFitter — {os.path.basename(path)}")
        self._dirty = False
        self._update_all()

    def export(self):
        if not self.project.audio_path:
            QMessageBox.information(self, "Ingen musik", "Åbn et musiknummer først.")
            return
        if not any(a.source is not None for a in self.project.assignments):
            QMessageBox.information(self, "Ingen videoer",
                                    "Læg mindst én video ind i et klip først.")
            return
        empty = sum(1 for a in self.project.assignments if a.source is None)
        if empty:
            answer = QMessageBox.question(
                self, "Der mangler videoer",
                f"{empty} klip har ingen video og bliver sorte i den færdige film.\n\n"
                "Vil du eksportere alligevel?")
            if answer != QMessageBox.Yes:
                return

        dialog = ExportDialog(self.project, self)
        if dialog.exec() != ExportDialog.Accepted:
            return
        settings = dialog.settings()
        if os.path.isfile(settings.output):
            answer = QMessageBox.question(
                self, "Filen findes allerede",
                f"{os.path.basename(settings.output)} findes i forvejen. Overskriv den?")
            if answer != QMessageBox.Yes:
                return

        self.stop_playback()
        progress = ProgressDialog(self)
        thread = RenderThread(self.project, settings, self)
        self._render_thread = thread
        thread.progress.connect(progress.set_progress)
        thread.logged.connect(progress.append_log)
        thread.finished_ok.connect(lambda path: self._export_done(progress, path))
        thread.failed.connect(lambda message: self._export_failed(progress, message))
        progress.cancel_button.clicked.connect(thread.cancel)
        thread.start()
        progress.exec()

    @staticmethod
    def _release(progress: ProgressDialog):
        try:
            progress.cancel_button.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass

    def _export_done(self, progress: ProgressDialog, path: str):
        self._release(progress)
        progress.accept()
        answer = QMessageBox.information(
            self, "Færdig", f"Videoen er gemt:\n{path}\n\nVil du åbne mappen?",
            QMessageBox.Yes | QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._reveal(path)

    def _export_failed(self, progress: ProgressDialog, message: str):
        self._release(progress)
        progress.reject()
        if "afbrudt" in message.lower():
            self.status.showMessage("Eksporten blev afbrudt")
            return
        QMessageBox.critical(self, "Eksporten fejlede", message)

    @staticmethod
    def _reveal(path: str):
        folder = os.path.dirname(os.path.abspath(path))
        try:
            if os.name == "nt":
                os.startfile(folder)  # noqa: S606
            else:
                import subprocess

                subprocess.Popen(["xdg-open", folder])
        except OSError:
            pass

    # ------------------------------------------------------------ diverse

    def show_help(self):
        QMessageBox.information(self, "Sådan gør du", HELP_TEXT)

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        videos = [p for p in paths if os.path.splitext(p)[1].lower() in media.VIDEO_EXT]
        tunes = [p for p in paths if os.path.splitext(p)[1].lower() in media.AUDIO_EXT]
        projects = [p for p in paths if p.lower().endswith(".vafit")]
        if projects:
            self.load_project(projects[0])
            return
        if tunes and not self.project.audio_path:
            self.load_music(tunes[0])
        elif tunes:
            answer = QMessageBox.question(self, "Skift musik",
                                          "Vil du skifte til det nye musiknummer?\n"
                                          "Dine klippunkter forsvinder.")
            if answer == QMessageBox.Yes:
                self.load_music(tunes[0])
        if videos:
            self.load_videos(videos)

    def closeEvent(self, event):  # noqa: N802
        if self._dirty:
            answer = QMessageBox.question(
                self, "Gem projektet?", "Vil du gemme dine ændringer inden du lukker?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.Yes:
                self.save_project()
        if self.music:
            self.music.stop()
        self.thumbs.stop()
        event.accept()


HELP_TEXT = """\
1. Åbn dit musiknummer (Ctrl+O).

2. Sæt klippunkter:
   • Tryk mellemrum for at afspille, og tryk M (eller Enter) i takt med musikken
     hvor du vil klippe. "Ryk til beat" retter automatisk små unøjagtigheder.
   • Eller brug "Automatisk…" og lad programmet sætte klip på hver 4., 8. eller
     16. slag.
   • Klippunkter kan trækkes med musen. Højreklik fjerner et.

3. Tilføj dine videoer (Ctrl+I) eller træk dem ind i vinduet.
   De bliver lagt ud på klippene i rækkefølge, og du kan med det samme se dem
   som billeder hen over musikken - så er det nemt at se om rækkefølgen
   passer. Brug ▲ ▼ og "Bland" til at flytte rundt, eller vælg en anden video
   i listen (også der vises et lille billede af hver video).

4. Er videoen længere end klippet, trækker du bare det lyse felt i
   filmstrimlen "Hele videoen" hen hvor klippet skal starte - eller bruger
   skyderen "Start i videoen". Klik "Afspil dette klip med musikken" for at
   høre og se om det sidder.

5. Eksportér (Ctrl+E). Programmet klipper det hele sammen og lægger musikken på.

Genveje: Mellemrum = afspil/pause · M eller Enter = sæt klip · Delete = fjern
klip · Ctrl+Z = fortryd · Piletaster = spol · Ctrl+piletast = spring til
klippunkt · Ctrl+B = automatiske klippunkter · Ctrl+E = eksportér.
"""
