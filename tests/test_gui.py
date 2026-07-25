"""Smoketest af brugerfladen. Kører uden skærm (offscreen).

    python tests/test_gui.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_core import make_media  # noqa: E402


def run() -> int:
    from PySide6.QtWidgets import QApplication

    from videofitter.main_window import MainWindow

    app = QApplication([])
    failures = []

    def check(condition, message):
        if not condition:
            failures.append(message)

    with tempfile.TemporaryDirectory(prefix="vafit_gui_") as folder:
        files = make_media(folder)
        window = MainWindow()
        window.show()

        window.load_music(files["music"])
        window._analysis_thread.wait(30000)
        app.processEvents()
        check(window.analysis is not None, "lydanalysen kom ikke igennem")
        check(window.waveform.duration > 19, "waveformen fik ingen lyd")

        window.load_videos([files["long"], files["short"]])
        check(len(window.project.sources) == 2, "videoerne blev ikke tilføjet")
        check(window.project.assignments[0].source is not None,
              "den første video blev ikke lagt ind i klippet")

        window.seek(5.0)
        window.add_cut_at_playhead()
        window.seek(10.0)
        window.add_cut_at_playhead()
        check(window.project.segment_count == 3, "klippunkterne blev ikke sat")
        check(window.table.rowCount() == 3, "listen følger ikke med")

        window.table.selectRow(0)
        app.processEvents()
        window._set_in_point(0, 2.0)
        check(abs(window.project.assignments[0].in_point - 2.0) < 0.01,
              "start i videoen blev ikke gemt")
        check(window.in_slider.value() > 0, "skyderen fulgte ikke med")

        # Miniaturebillederne hentes i baggrunden og skal dukke op af sig selv
        deadline = time.time() + 30
        image = None
        while time.time() < deadline:
            image = window.thumbs.get(files["long"], 1.0, 54)
            if image is not None:
                break
            app.processEvents()
            time.sleep(0.05)
        check(image is not None and not image.isNull(),
              "der kom aldrig et miniaturebillede fra videoen")
        if image is not None and not image.isNull():
            check(image.height() == 54, f"forkert højde på billedet: {image.height()}")

        # Filmstrimlen viser den video der ligger i det valgte klip
        assignment = window.project.assignments[0]
        source = window.project.sources[assignment.source]
        check(window.strip.path == source.path, "filmstrimlen viser den forkerte video")
        check(abs(window.strip.source_duration - source.duration) < 0.1,
              "filmstrimlen kender ikke videoens længde")

        # Trækkes udsnittet i strimlen, flytter klippets startpunkt sig med
        window.strip._emit(1.5)
        app.processEvents()
        check(abs(window.project.assignments[0].in_point - 1.5) < 0.05,
              "træk i filmstrimlen flyttede ikke starten")
        window._set_in_point(0, 2.0)

        before = [a.source for a in window.project.assignments]
        window.move_assignment(1)
        check([a.source for a in window.project.assignments] != before,
              "videoen blev ikke flyttet")
        window.undo()
        check([a.source for a in window.project.assignments] == before,
              "fortryd virkede ikke")

        window.remove_cut(0)
        check(window.project.segment_count == 2, "klippunktet blev ikke fjernet")

        path = os.path.join(folder, "test.vafit")
        window.project.save(path)
        window.load_project(path)
        window._analysis_thread.wait(30000)
        check(window.project.segment_count == 2, "projektet kom ikke rigtigt ind igen")

        window._dirty = False
        window.close()

    for message in failures:
        print("  FEJL ", message)
    print("Brugerfladen virker" if not failures else f"{len(failures)} fejl")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(run())
