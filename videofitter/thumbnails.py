"""Fælles lager af miniaturebilleder fra videoerne.

Billederne hentes med ffmpeg i baggrunden, så programmet ikke går i stå.
Den der skal bruge et billede spørger bare efter det: er det ikke klar
endnu, kommer der et `updated`-signal når det er, og så tegnes der igen.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap

from . import media

DEFAULT_HEIGHT = 56
MAX_ITEMS = 900


def _key(path: str, seconds: float, height: int) -> tuple:
    # Rundes af, så små justeringer ikke laver et nyt billede hver gang
    return path, round(max(0.0, seconds), 2), height


class _Worker(QThread):
    """Henter ét billede ad gangen fra køen - nyeste ønske først."""

    done = Signal(object, bytes)

    def __init__(self, jobs: list, lock: threading.Lock, wake: threading.Event, parent=None):
        super().__init__(parent)
        self._jobs = jobs
        self._lock = lock
        self._wake = wake
        self._stop = False

    def stop(self):
        self._stop = True
        self._wake.set()

    def run(self):
        while not self._stop:
            with self._lock:
                job = self._jobs.pop() if self._jobs else None
                if not self._jobs:
                    self._wake.clear()
            if job is None:
                self._wake.wait(0.2)
                continue
            path, seconds, height = job
            data = b""
            try:
                proc = media.run([
                    media.ffmpeg_path(), "-v", "error",
                    "-ss", f"{seconds:.3f}", "-i", path,
                    "-frames:v", "1", "-vf", f"scale=-2:{height}",
                    "-f", "image2", "-vcodec", "mjpeg", "-",
                ])
                data = proc.stdout or b""
            except Exception:
                data = b""
            if not self._stop:
                self.done.emit(job, data)


class ThumbnailCache(QObject):
    updated = Signal()

    def __init__(self, parent=None, workers: int = 3):
        super().__init__(parent)
        self._images: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._jobs: list[tuple] = []
        self._queued: set[tuple] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()

        self._notify = QTimer(self)
        self._notify.setSingleShot(True)
        self._notify.setInterval(70)
        self._notify.timeout.connect(self.updated)

        self._workers = [_Worker(self._jobs, self._lock, self._wake, self)
                         for _ in range(max(1, workers))]
        for worker in self._workers:
            worker.done.connect(self._store)
            worker.start()

    # ------------------------------------------------------------------ brug

    def get(self, path: str, seconds: float, height: int = DEFAULT_HEIGHT) -> QPixmap | None:
        """Billedet hvis det er klar. Ellers None - og så hentes det."""
        key = _key(path, seconds, height)
        image = self._images.get(key)
        if image is not None:
            self._images.move_to_end(key)
            return image if not image.isNull() else None
        self._request(key)
        return None

    def nearest(self, path: str, seconds: float, height: int = DEFAULT_HEIGHT) -> QPixmap | None:
        """Et billede fra nogenlunde samme sted - pænt at vise mens man venter."""
        best, best_distance = None, 3.0
        for (other_path, other_time, other_height), image in self._images.items():
            if other_path != path or other_height != height or image.isNull():
                continue
            distance = abs(other_time - seconds)
            if distance < best_distance:
                best, best_distance = image, distance
        return best

    def _request(self, key: tuple):
        with self._lock:
            if key in self._queued:
                return
            self._queued.add(key)
            self._jobs.append(key)
            # Hold køen kort - gamle ønsker er sjældent dem brugeren venter på
            while len(self._jobs) > 120:
                self._queued.discard(self._jobs.pop(0))
        self._wake.set()

    def _store(self, key: tuple, data: bytes):
        image = QPixmap()
        if data:
            image.loadFromData(data, "JPG")
        self._images[key] = image
        self._images.move_to_end(key)
        while len(self._images) > MAX_ITEMS:
            self._images.popitem(last=False)
        with self._lock:
            self._queued.discard(key)
        if not self._notify.isActive():
            self._notify.start()

    def forget(self, path: str):
        for key in [k for k in self._images if k[0] == path]:
            del self._images[key]

    def stop(self):
        for worker in self._workers:
            worker.stop()
        for worker in self._workers:
            worker.wait(1500)
