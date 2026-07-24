"""Find og kald ffmpeg/ffprobe, og hent info om mediefiler."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".webm", ".wmv", ".mpg", ".mpeg"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".aiff", ".aif"}

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class FFmpegMissing(RuntimeError):
    pass


def _app_dir() -> str:
    """Mappen hvor programmet ligger (også når det er pakket med PyInstaller)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _candidates(name: str) -> list[str]:
    exe = name + (".exe" if sys.platform == "win32" else "")
    found = [
        os.environ.get("VIDEOFITTER_" + name.upper()),
        os.path.join(_app_dir(), exe),
        os.path.join(_app_dir(), "ffmpeg", exe),
        os.path.join(_app_dir(), "ffmpeg", "bin", exe),
        os.path.join(_app_dir(), "bin", exe),
        shutil.which(name),
    ]
    return [p for p in found if p and os.path.isfile(p)]


@lru_cache(maxsize=1)
def ffmpeg_path() -> str:
    for path in _candidates("ffmpeg"):
        return path
    try:  # pip install imageio-ffmpeg giver en indbygget ffmpeg
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raise FFmpegMissing(
        "ffmpeg blev ikke fundet.\n\n"
        "Løsning: læg ffmpeg.exe i mappen 'ffmpeg' ved siden af programmet, "
        "eller installer ffmpeg og sørg for at det ligger i PATH."
    )


@lru_cache(maxsize=1)
def ffprobe_path() -> str | None:
    """ffprobe er valgfri - uden den læser vi info fra ffmpeg's egen output."""
    for path in _candidates("ffprobe"):
        return path
    return None


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
        **kwargs,
    )


def popen(cmd: list[str], **kwargs) -> subprocess.Popen:
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        **kwargs,
    )


@dataclass
class MediaInfo:
    path: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_video: bool = False
    has_audio: bool = False

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\d+:\d+.*?: Video:.*?(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")


def _parse_ffmpeg_banner(path: str) -> MediaInfo:
    proc = run([ffmpeg_path(), "-hide_banner", "-i", path])
    text = proc.stderr.decode("utf-8", "replace")
    info = MediaInfo(path=path)
    m = _DUR_RE.search(text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = _VIDEO_RE.search(text)
    if m:
        info.has_video = True
        info.width, info.height = int(m.group(1)), int(m.group(2))
        tail = text[m.end() : m.end() + 200]
        f = _FPS_RE.search(tail)
        if f:
            info.fps = float(f.group(1))
    info.has_audio = ": Audio:" in text
    return info


def probe(path: str) -> MediaInfo:
    """Læs varighed/opløsning/fps. Bruger ffprobe hvis den findes, ellers ffmpeg."""
    probe_exe = ffprobe_path()
    if not probe_exe:
        return _parse_ffmpeg_banner(path)

    proc = run([probe_exe, "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", path])
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return _parse_ffmpeg_banner(path)

    info = MediaInfo(path=path)
    try:
        info.duration = float(data.get("format", {}).get("duration", 0.0))
    except (TypeError, ValueError):
        info.duration = 0.0

    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        if kind == "video" and not info.has_video:
            # Album-covers i mp3-filer optræder som video - dem springer vi over
            if stream.get("disposition", {}).get("attached_pic"):
                continue
            info.has_video = True
            info.width = int(stream.get("width") or 0)
            info.height = int(stream.get("height") or 0)
            info.fps = _parse_rate(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
            if not info.duration:
                try:
                    info.duration = float(stream.get("duration", 0.0))
                except (TypeError, ValueError):
                    pass
            # Roteret optagelse (telefon): byt bredde/højde
            if _rotation(stream) in (90, 270):
                info.width, info.height = info.height, info.width
        elif kind == "audio":
            info.has_audio = True
            if not info.duration:
                try:
                    info.duration = float(stream.get("duration", 0.0))
                except (TypeError, ValueError):
                    pass

    if info.duration <= 0:
        return _parse_ffmpeg_banner(path)
    return info


def _parse_rate(value) -> float:
    if not value:
        return 0.0
    try:
        if "/" in str(value):
            num, den = str(value).split("/")
            return float(num) / float(den) if float(den) else 0.0
        return float(value)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _rotation(stream: dict) -> int:
    tag = stream.get("tags", {}).get("rotate")
    if tag:
        try:
            return abs(int(float(tag))) % 360
        except ValueError:
            pass
    for side in stream.get("side_data_list", []) or []:
        if "rotation" in side:
            try:
                return abs(int(float(side["rotation"]))) % 360
            except (TypeError, ValueError):
                pass
    return 0


def format_time(seconds: float, with_ms: bool = True) -> str:
    seconds = max(0.0, float(seconds))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(int(minutes), 60)
    if with_ms:
        base = f"{minutes:02d}:{sec:05.2f}"
    else:
        base = f"{minutes:02d}:{int(sec):02d}"
    return f"{hours}:{base}" if hours else base
