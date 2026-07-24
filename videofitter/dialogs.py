"""Dialoger: automatiske klippunkter, eksport-indstillinger og fremdrift."""

from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QProgressBar, QPushButton, QRadioButton, QSpinBox, QVBoxLayout,
)

from . import render
from .project import Project
from .render import QUALITY, RenderSettings, Renderer


class AutoCutDialog(QDialog):
    """Læg klippunkter automatisk - enten på beatet eller med faste mellemrum."""

    def __init__(self, project: Project, bpm: float, beats: np.ndarray, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sæt klippunkter automatisk")
        self.project = project
        self.beats = beats if beats is not None else np.zeros(0)

        self.beat_mode = QRadioButton("Følg musikkens beat")
        self.time_mode = QRadioButton("Fast længde pr. klip")
        self.beat_mode.setChecked(bpm > 0 and len(self.beats) > 1)
        self.time_mode.setChecked(not self.beat_mode.isChecked())
        self.beat_mode.setEnabled(bpm > 0 and len(self.beats) > 1)

        self.bpm = QDoubleSpinBox()
        self.bpm.setRange(20.0, 300.0)
        self.bpm.setDecimals(1)
        self.bpm.setSuffix(" BPM")
        self.bpm.setValue(bpm if bpm > 0 else 120.0)

        self.every = QSpinBox()
        self.every.setRange(1, 64)
        self.every.setValue(8)
        self.every.setSuffix(" slag pr. klip")

        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(0.3, 60.0)
        self.seconds.setSingleStep(0.5)
        self.seconds.setDecimals(2)
        self.seconds.setValue(3.0)
        self.seconds.setSuffix(" sek. pr. klip")

        self.start = QDoubleSpinBox()
        self.start.setRange(0.0, max(1.0, project.audio_duration))
        self.start.setDecimals(2)
        self.start.setSuffix(" sek.")
        self.start.setValue(float(self.beats[0]) if len(self.beats) else project.music_start)

        self.replace = QCheckBox("Erstat de klippunkter jeg allerede har sat")
        self.replace.setChecked(True)

        self.summary = QLabel()
        self.summary.setWordWrap(True)

        beat_box = QGroupBox()
        beat_form = QFormLayout(beat_box)
        beat_form.addRow(self.beat_mode)
        beat_form.addRow("Tempo:", self.bpm)
        beat_form.addRow("Klip hver:", self.every)

        time_box = QGroupBox()
        time_form = QFormLayout(time_box)
        time_form.addRow(self.time_mode)
        time_form.addRow("Længde:", self.seconds)

        form = QFormLayout()
        form.addRow("Første klip ved:", self.start)
        form.addRow(self.replace)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Sæt klippunkter")
        buttons.button(QDialogButtonBox.Cancel).setText("Annullér")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(beat_box)
        layout.addWidget(time_box)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(buttons)

        for widget in (self.bpm, self.every, self.seconds, self.start):
            widget.valueChanged.connect(self._update)
        for widget in (self.beat_mode, self.time_mode):
            widget.toggled.connect(self._update)
        self.replace.toggled.connect(self._update)
        self._update()

    def interval(self) -> float:
        if self.beat_mode.isChecked():
            return 60.0 / max(self.bpm.value(), 1.0) * self.every.value()
        return self.seconds.value()

    def cuts(self) -> list[float]:
        step = self.interval()
        if step <= 0.05:
            return []
        start = max(self.start.value(), self.project.music_start)
        times = np.arange(start, self.project.music_end - 0.05, step)
        cuts = [float(t) for t in times if t > self.project.music_start + 0.05]
        if not self.replace.isChecked():
            cuts += list(self.project.cuts)
        return sorted(set(round(c, 3) for c in cuts))

    def _update(self):
        step = self.interval()
        count = len(self.cuts()) + 1
        self.summary.setText(
            f"Giver <b>{count} klip</b> á ca. {step:.2f} sekunder.<br>"
            f"Du skal altså bruge {count} videoer for at fylde hele nummeret."
        )


class ExportDialog(QDialog):
    """Vælg fil, format og kvalitet inden eksporten."""

    PRESETS = [
        ("Som videoerne (auto)", 0, 0),
        ("1920 x 1080 (Full HD)", 1920, 1080),
        ("1080 x 1920 (mobil/stående)", 1080, 1920),
        ("1080 x 1080 (kvadratisk)", 1080, 1080),
        ("1280 x 720 (HD)", 1280, 720),
        ("3840 x 2160 (4K)", 3840, 2160),
    ]
    FPS = ["Som videoerne (auto)", "24", "25", "30", "50", "60"]

    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Eksportér video")
        self.project = project
        self.auto = render.suggest_settings(project, "")

        base = os.path.splitext(os.path.basename(project.audio_path or "video"))[0]
        folder = os.path.dirname(project.file_path or project.audio_path or os.getcwd())
        self.output = QLineEdit(os.path.join(folder, f"{base} - færdig.mp4"))
        browse = QPushButton("Vælg…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.output, 1)
        path_row.addWidget(browse)

        self.size = QComboBox()
        self.size.addItems([p[0] for p in self.PRESETS])
        self.fps = QComboBox()
        self.fps.addItems(self.FPS)
        self.quality = QComboBox()
        self.quality.addItems(list(QUALITY.keys()))
        self.quality.setCurrentText(render.DEFAULT_QUALITY)
        self.fade = QCheckBox("Fade musikken ud til sidst (1,5 sek.)")

        info = QLabel(
            f"Auto betyder: {self.auto.width} x {self.auto.height} ved "
            f"{self.auto.fps:g} billeder/sek."
        )
        info.setStyleSheet("color: #888;")

        form = QFormLayout()
        form.addRow("Gem som:", path_row)
        form.addRow("Størrelse:", self.size)
        form.addRow("Billeder pr. sek.:", self.fps)
        form.addRow("Kvalitet:", self.quality)
        form.addRow("", self.fade)
        form.addRow("", info)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Start eksport")
        buttons.button(QDialogButtonBox.Cancel).setText("Annullér")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.resize(560, 260)

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(self, "Gem færdig video",
                                              self.output.text(), "Video (*.mp4)")
        if path:
            if not path.lower().endswith(".mp4"):
                path += ".mp4"
            self.output.setText(path)

    def settings(self) -> RenderSettings:
        index = self.size.currentIndex()
        _, width, height = self.PRESETS[index]
        if not width:
            width, height = self.auto.width, self.auto.height
        fps_text = self.fps.currentText()
        fps = self.auto.fps if fps_text.startswith("Som") else float(fps_text)
        path = self.output.text().strip()
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        return RenderSettings(
            output=path, width=width + width % 2, height=height + height % 2,
            fps=fps or 30.0, quality=self.quality.currentText(),
            fade_out=1.5 if self.fade.isChecked() else 0.0,
        )


class RenderThread(QThread):
    progress = Signal(float, str)
    logged = Signal(str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, project: Project, settings: RenderSettings, parent=None):
        super().__init__(parent)
        self.renderer = Renderer(
            project, settings,
            on_progress=lambda frac, text: self.progress.emit(frac, text),
            on_log=lambda text: self.logged.emit(text),
        )

    def run(self):
        try:
            self.finished_ok.emit(self.renderer.run())
        except Exception as error:  # ffmpeg-fejl, manglende filer m.m.
            self.failed.emit(str(error))

    def cancel(self):
        self.renderer.cancel()


class ProgressDialog(QDialog):
    """Viser hvor langt eksporten er nået."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Eksporterer…")
        self.setModal(True)
        self.cancelled = False

        self.label = QLabel("Gør klar…")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setVisible(False)
        self.log.setMaximumBlockCount(500)

        self.details = QPushButton("Vis detaljer")
        self.details.setCheckable(True)
        self.details.toggled.connect(self._toggle_log)
        self.cancel_button = QPushButton("Afbryd")

        row = QHBoxLayout()
        row.addWidget(self.details)
        row.addStretch(1)
        row.addWidget(self.cancel_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addLayout(row)
        layout.addWidget(self.log)
        self.resize(520, 160)

    def _toggle_log(self, shown: bool):
        self.log.setVisible(shown)
        self.details.setText("Skjul detaljer" if shown else "Vis detaljer")
        self.resize(self.width(), 420 if shown else 160)

    def set_progress(self, fraction: float, text: str):
        self.bar.setValue(int(max(0.0, min(fraction, 1.0)) * 1000))
        self.label.setText(f"{text} — {fraction * 100:.0f} %")

    def append_log(self, text: str):
        self.log.appendPlainText(text)

    def closeEvent(self, event):  # noqa: N802
        self.cancel_button.click()
        event.ignore()
