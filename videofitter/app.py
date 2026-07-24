"""Programstart."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from . import media
from .main_window import MainWindow


def _dark_palette() -> QPalette:
    palette = QPalette()
    window = QColor("#22262e")
    base = QColor("#1b1f26")
    text = QColor("#e6ebf2")
    palette.setColor(QPalette.Window, window)
    palette.setColor(QPalette.WindowText, text)
    palette.setColor(QPalette.Base, base)
    palette.setColor(QPalette.AlternateBase, window)
    palette.setColor(QPalette.ToolTipBase, base)
    palette.setColor(QPalette.ToolTipText, text)
    palette.setColor(QPalette.Text, text)
    palette.setColor(QPalette.Button, QColor("#2b313b"))
    palette.setColor(QPalette.ButtonText, text)
    palette.setColor(QPalette.Highlight, QColor("#2d7dd2"))
    palette.setColor(QPalette.HighlightedText, Qt.white)
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor("#6d7684"))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#6d7684"))
    return palette


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName("VideoAudioFitter")
    app.setOrganizationName("VideoAudioFitter")
    app.setStyle("Fusion")
    app.setPalette(_dark_palette())

    window = MainWindow()
    window.show()

    try:
        media.ffmpeg_path()
    except media.FFmpegMissing as error:
        QMessageBox.critical(window, "ffmpeg mangler", str(error))

    for argument in argv[1:]:
        lower = argument.lower()
        if lower.endswith(".vafit"):
            window.load_project(argument)
        elif any(lower.endswith(ext) for ext in media.AUDIO_EXT):
            window.load_music(argument)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
