"""Eksport: renderer hvert segment for sig og samler dem med musikken."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass

from . import media
from .project import EPS, FILL_FREEZE, Project

QUALITY = {
    "Høj (langsomst)": ("18", "slow"),
    "Normal": ("20", "medium"),
    "Hurtig": ("23", "veryfast"),
}
DEFAULT_QUALITY = "Normal"


@dataclass
class RenderSettings:
    output: str
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    quality: str = DEFAULT_QUALITY
    fade_out: float = 0.0
    audio_bitrate: str = "320k"

    @property
    def crf(self) -> str:
        return QUALITY.get(self.quality, QUALITY[DEFAULT_QUALITY])[0]

    @property
    def preset(self) -> str:
        return QUALITY.get(self.quality, QUALITY[DEFAULT_QUALITY])[1]


def suggest_settings(project: Project, output: str) -> RenderSettings:
    """Gæt fornuftige eksport-indstillinger ud fra den første video i projektet."""
    width, height, fps = 1920, 1080, 30.0
    for assignment in project.assignments:
        if assignment.source is None:
            continue
        source = project.sources[assignment.source]
        if source.width and source.height:
            width, height = source.width, source.height
            if source.fps:
                fps = round(source.fps, 3)
            break
    # Ulige tal duer ikke til h.264
    width += width % 2
    height += height % 2
    return RenderSettings(output=output, width=width, height=height, fps=fps)


def _fit_filter(settings: RenderSettings) -> str:
    return (
        f"scale={settings.width}:{settings.height}:force_original_aspect_ratio=decrease,"
        f"pad={settings.width}:{settings.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1"
    )


def _encode_args(settings: RenderSettings) -> list[str]:
    return [
        "-c:v", "libx264", "-preset", settings.preset, "-crf", settings.crf,
        "-pix_fmt", "yuv420p", "-an",
    ]


def segment_command(project: Project, index: int, settings: RenderSettings,
                    out_file: str) -> list[str]:
    """Byg ffmpeg-kommandoen for ét segment."""
    segment = project.segments()[index]
    assignment = project.assignments[index]
    duration = segment.duration
    ffmpeg = media.ffmpeg_path()
    base = [ffmpeg, "-y", "-v", "error", "-nostats", "-progress", "pipe:1"]

    if assignment.source is None:
        # Ingen video valgt: læg sort ind, så musikken stadig passer
        return base + [
            "-f", "lavfi",
            "-i", f"color=c=black:s={settings.width}x{settings.height}:r={settings.fps}",
            "-t", f"{duration:.4f}",
            *_encode_args(settings), out_file,
        ]

    source = project.sources[assignment.source]
    in_point = max(0.0, assignment.in_point)
    available = max(0.0, source.duration - in_point)
    filters = [_fit_filter(settings)]

    if available >= duration - EPS:
        # Normaltilfældet: videoen er lang nok, vi tager bare det stykke der skal bruges
        filters.append(f"fps={settings.fps}")
    elif assignment.fill == FILL_FREEZE:
        filters.append(f"fps={settings.fps}")
        filters.append(f"tpad=stop_mode=clone:stop_duration={duration - available:.4f}")
    else:
        # For kort video: sæt farten ned så den fylder hele segmentet
        factor = duration / available if available > 0.04 else 1.0
        filters.append(f"setpts={factor:.6f}*PTS")
        filters.append(f"fps={settings.fps}")

    return base + [
        "-ss", f"{in_point:.4f}", "-i", source.path,
        "-t", f"{duration:.4f}",
        "-vf", ",".join(filters),
        *_encode_args(settings), out_file,
    ]


def concat_command(list_file: str, project: Project, settings: RenderSettings) -> list[str]:
    total = project.total_duration
    cmd = [
        media.ffmpeg_path(), "-y", "-v", "error", "-nostats", "-progress", "pipe:1",
        "-f", "concat", "-safe", "0", "-i", list_file,
        "-ss", f"{project.music_start:.4f}", "-i", project.audio_path,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy", "-c:a", "aac", "-b:a", settings.audio_bitrate,
        "-t", f"{total:.4f}",
    ]
    if settings.fade_out > 0.05 and total > settings.fade_out:
        cmd += ["-af", f"afade=t=out:st={total - settings.fade_out:.3f}:d={settings.fade_out:.3f}"]
    cmd += ["-movflags", "+faststart", settings.output]
    return cmd


_TIME_RE = re.compile(r"out_time_us=(\d+)")


class RenderError(RuntimeError):
    pass


class Renderer:
    """Kører eksporten. Kald run() i en baggrundstråd."""

    def __init__(self, project: Project, settings: RenderSettings,
                 on_progress=None, on_log=None):
        self.project = project
        self.settings = settings
        self.on_progress = on_progress or (lambda frac, text: None)
        self.on_log = on_log or (lambda text: None)
        self.cancelled = threading.Event()
        self._process = None

    def cancel(self) -> None:
        self.cancelled.set()
        process = self._process
        if process and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass

    def _run_step(self, cmd: list[str], duration: float,
                  done_before: float, total_work: float, label: str) -> None:
        self.on_log("$ " + " ".join(cmd))
        self._process = media.popen(cmd)
        errors: list[str] = []
        for line in self._process.stdout:
            line = line.strip()
            match = _TIME_RE.match(line)
            if match:
                seconds = int(match.group(1)) / 1_000_000.0
                done = done_before + min(seconds, duration)
                self.on_progress(done / total_work if total_work else 0.0, label)
            elif line and not line.startswith(("frame=", "fps=", "bitrate=", "total_size=",
                                               "out_time=", "dup_frames=", "drop_frames=",
                                               "speed=", "progress=", "stream_")):
                errors.append(line)
                self.on_log(line)
        code = self._process.wait()
        self._process = None
        if self.cancelled.is_set():
            raise RenderError("Eksporten blev afbrudt.")
        if code != 0:
            detail = "\n".join(errors[-6:]) or f"ffmpeg afsluttede med kode {code}"
            raise RenderError(f"{label} fejlede:\n{detail}")

    def run(self) -> str:
        project, settings = self.project, self.settings
        if not project.audio_path:
            raise RenderError("Der er ikke valgt noget musiknummer.")
        segments = project.segments()
        if not segments:
            raise RenderError("Der er ingen segmenter at eksportere.")

        work = sum(s.duration for s in segments)
        total_work = work + project.total_duration  # segmenter + samling
        temp_dir = tempfile.mkdtemp(prefix="videofitter_")
        done = 0.0
        try:
            parts = []
            for i, segment in enumerate(segments):
                if self.cancelled.is_set():
                    raise RenderError("Eksporten blev afbrudt.")
                part = os.path.join(temp_dir, f"seg_{i:04d}.mp4")
                label = f"Klip {i + 1} af {len(segments)}"
                self.on_progress(done / total_work, label)
                self._run_step(segment_command(project, i, settings, part),
                               segment.duration, done, total_work, label)
                parts.append(part)
                done += segment.duration

            list_file = os.path.join(temp_dir, "liste.txt")
            with open(list_file, "w", encoding="utf-8") as handle:
                for part in parts:
                    safe = part.replace("\\", "/").replace("'", "'\\''")
                    handle.write(f"file '{safe}'\n")

            label = "Samler video og musik"
            self.on_progress(done / total_work, label)
            self._run_step(concat_command(list_file, project, settings),
                           project.total_duration, done, total_work, label)
            self.on_progress(1.0, "Færdig")
            return settings.output
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
