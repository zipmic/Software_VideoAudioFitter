"""Projektmodellen: musikken, klippunkterne og hvilken video der ligger hvor."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict

from . import media

EPS = 0.02  # 20 ms slæk, så afrunding ikke giver falske fejl

FILL_SLOW = "slow"
FILL_FREEZE = "freeze"
FILL_LABELS = {FILL_SLOW: "Sæt farten ned", FILL_FREEZE: "Frys sidste billede"}


@dataclass
class Source:
    """En importeret videofil."""

    path: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @classmethod
    def from_file(cls, path: str) -> "Source":
        info = media.probe(path)
        return cls(path=path, duration=info.duration, width=info.width,
                   height=info.height, fps=info.fps)


@dataclass
class Assignment:
    """Hvilken video der ligger i ét segment, og hvor i videoen den starter."""

    source: int | None = None
    in_point: float = 0.0
    fill: str = FILL_SLOW


@dataclass
class Segment:
    index: int
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class Project:
    audio_path: str = ""
    audio_duration: float = 0.0
    music_start: float = 0.0
    music_end: float = 0.0
    cuts: list[float] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    assignments: list[Assignment] = field(default_factory=lambda: [Assignment()])
    file_path: str = ""

    # ---------------------------------------------------------------- musik

    def set_audio(self, path: str, duration: float) -> None:
        self.audio_path = path
        self.audio_duration = duration
        self.music_start = 0.0
        self.music_end = duration
        self.cuts = []
        self.assignments = [Assignment()]

    @property
    def total_duration(self) -> float:
        return max(0.0, self.music_end - self.music_start)

    def set_range(self, start: float, end: float) -> None:
        start = max(0.0, min(start, self.audio_duration))
        end = max(start, min(end, self.audio_duration))
        self.music_start, self.music_end = start, end
        self.cuts = [c for c in self.cuts if start < c < end]
        self._resize_assignments()

    # ------------------------------------------------------------ segmenter

    def segments(self) -> list[Segment]:
        edges = [self.music_start] + sorted(self.cuts) + [self.music_end]
        return [Segment(i, edges[i], edges[i + 1]) for i in range(len(edges) - 1)]

    @property
    def segment_count(self) -> int:
        return len(self.cuts) + 1

    def _resize_assignments(self) -> None:
        while len(self.assignments) < self.segment_count:
            self.assignments.append(Assignment())
        del self.assignments[self.segment_count :]

    def add_cut(self, time: float, min_gap: float = 0.15) -> int | None:
        """Sæt et klippunkt. Returnerer nummeret på det nye segment."""
        if not (self.music_start + min_gap <= time <= self.music_end - min_gap):
            return None
        if any(abs(c - time) < min_gap for c in self.cuts):
            return None
        self.cuts.append(time)
        self.cuts.sort()
        index = self.cuts.index(time)
        # Segment nr. index bliver delt i to - det nye stykke starter tomt
        self.assignments.insert(index + 1, Assignment())
        self._resize_assignments()
        return index + 1

    def remove_cut(self, index: int) -> None:
        """Fjern et klippunkt - de to segmenter omkring smelter sammen."""
        if not 0 <= index < len(self.cuts):
            return
        del self.cuts[index]
        # Videoen i det bageste af de to segmenter ryger tilbage i puljen
        if index + 1 < len(self.assignments):
            del self.assignments[index + 1]
        self._resize_assignments()

    def move_cut(self, index: int, time: float, min_gap: float = 0.15) -> bool:
        if not 0 <= index < len(self.cuts):
            return False
        low = self.cuts[index - 1] if index > 0 else self.music_start
        high = self.cuts[index + 1] if index + 1 < len(self.cuts) else self.music_end
        time = max(low + min_gap, min(time, high - min_gap))
        if time <= low or time >= high:
            return False
        self.cuts[index] = time
        return True

    def nearest_cut(self, time: float, max_distance: float) -> int | None:
        best, best_dist = None, max_distance
        for i, cut in enumerate(self.cuts):
            dist = abs(cut - time)
            if dist <= best_dist:
                best, best_dist = i, dist
        return best

    def set_cuts(self, cuts: list[float]) -> None:
        """Erstat alle klippunkter, men behold rækkefølgen af de valgte videoer."""
        used = [a for a in self.assignments if a.source is not None]
        self.cuts = sorted({round(c, 4) for c in cuts
                            if self.music_start < c < self.music_end})
        self.assignments = [Assignment() for _ in range(self.segment_count)]
        for slot, assignment in zip(self.assignments, used):
            slot.source = assignment.source
            slot.in_point = assignment.in_point
            slot.fill = assignment.fill
        self.fit_all_in_points()

    # -------------------------------------------------------------- videoer

    def add_sources(self, paths: list[str]) -> list[int]:
        added = []
        for path in paths:
            self.sources.append(Source.from_file(path))
            added.append(len(self.sources) - 1)
        return added

    def remove_source(self, index: int) -> None:
        if not 0 <= index < len(self.sources):
            return
        del self.sources[index]
        for assignment in self.assignments:
            if assignment.source == index:
                assignment.source = None
                assignment.in_point = 0.0
            elif assignment.source is not None and assignment.source > index:
                assignment.source -= 1

    def unused_sources(self) -> list[int]:
        used = {a.source for a in self.assignments if a.source is not None}
        return [i for i in range(len(self.sources)) if i not in used]

    def assign(self, segment_index: int, source: int | None, in_point: float | None = None) -> None:
        if not 0 <= segment_index < len(self.assignments):
            return
        assignment = self.assignments[segment_index]
        assignment.source = source
        assignment.in_point = 0.0 if in_point is None else in_point
        self.fit_in_point(segment_index)

    def auto_assign(self, only_empty: bool = True) -> int:
        """Fordel videoerne i rækkefølge ud på segmenterne."""
        segments = self.segments()
        if not only_empty:
            for assignment in self.assignments:
                assignment.source = None
                assignment.in_point = 0.0
        pool = self.unused_sources()
        placed = 0
        for i, assignment in enumerate(self.assignments):
            if assignment.source is not None or not pool:
                continue
            assignment.source = pool.pop(0)
            assignment.in_point = 0.0
            self.fit_in_point(i)
            placed += 1
        del segments
        return placed

    def swap(self, a: int, b: int) -> None:
        if 0 <= a < len(self.assignments) and 0 <= b < len(self.assignments):
            self.assignments[a], self.assignments[b] = self.assignments[b], self.assignments[a]
            self.fit_in_point(a)
            self.fit_in_point(b)

    # ------------------------------------------------------- start i videoen

    def max_in_point(self, segment_index: int) -> float:
        """Hvor langt inde i videoen man højst kan starte og stadig fylde segmentet."""
        assignment = self.assignments[segment_index]
        if assignment.source is None:
            return 0.0
        source = self.sources[assignment.source]
        need = self.segments()[segment_index].duration
        return max(0.0, source.duration - need)

    def in_point_limit(self, segment_index: int) -> float:
        """Så langt inde i videoen man kan skrue starten hen.

        Er videoen længere end klippet, er grænsen der hvor den lige akkurat
        når at fylde. Er den kortere, må man stadig gerne springe noget over -
        så bliver resten fyldt ud efter den valgte metode.
        """
        assignment = self.assignments[segment_index]
        if assignment.source is None:
            return 0.0
        limit = self.max_in_point(segment_index)
        if limit > 0:
            return limit
        return max(0.0, self.sources[assignment.source].duration - 0.1)

    def fit_in_point(self, segment_index: int) -> None:
        if not 0 <= segment_index < len(self.assignments):
            return
        assignment = self.assignments[segment_index]
        if assignment.source is None:
            assignment.in_point = 0.0
            return
        assignment.in_point = max(0.0, min(assignment.in_point,
                                           self.in_point_limit(segment_index)))

    def fit_all_in_points(self) -> None:
        for i in range(len(self.assignments)):
            self.fit_in_point(i)

    def center_in_point(self, segment_index: int) -> None:
        assignment = self.assignments[segment_index]
        if assignment.source is None:
            return
        source = self.sources[assignment.source]
        need = self.segments()[segment_index].duration
        assignment.in_point = max(0.0, (source.duration - need) / 2.0)
        self.fit_in_point(segment_index)

    # ---------------------------------------------------------------- status

    def segment_status(self, segment_index: int) -> tuple[str, str]:
        """(status, forklaring) - bruges til farverne i listen."""
        segment = self.segments()[segment_index]
        assignment = self.assignments[segment_index]
        if assignment.source is None:
            return "empty", "Ingen video — bliver sort"
        source = self.sources[assignment.source]
        available = source.duration - assignment.in_point
        missing = segment.duration - available
        if missing > EPS:
            label = FILL_LABELS.get(assignment.fill, assignment.fill).lower()
            return "short", f"Mangler {missing:.1f} s — {label}"
        spare = source.duration - segment.duration
        return "ok", f"{spare:.1f} s at rykke med"

    def has_problems(self) -> bool:
        return any(self.segment_status(i)[0] != "ok" for i in range(self.segment_count))

    # ------------------------------------------------------------- gem/åbn

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "audio_path": self.audio_path,
            "audio_duration": self.audio_duration,
            "music_start": self.music_start,
            "music_end": self.music_end,
            "cuts": self.cuts,
            "sources": [asdict(s) for s in self.sources],
            "assignments": [asdict(a) for a in self.assignments],
        }

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, ensure_ascii=False)
        self.file_path = path

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        project = cls(
            audio_path=data.get("audio_path", ""),
            audio_duration=float(data.get("audio_duration", 0.0)),
            music_start=float(data.get("music_start", 0.0)),
            music_end=float(data.get("music_end", 0.0)),
            cuts=[float(c) for c in data.get("cuts", [])],
            sources=[Source(**s) for s in data.get("sources", [])],
            assignments=[Assignment(**a) for a in data.get("assignments", [])],
            file_path=path,
        )
        if project.music_end <= 0:
            project.music_end = project.audio_duration
        project._resize_assignments()
        return project

    def missing_files(self) -> list[str]:
        missing = [s.path for s in self.sources if not os.path.isfile(s.path)]
        if self.audio_path and not os.path.isfile(self.audio_path):
            missing.insert(0, self.audio_path)
        return missing
