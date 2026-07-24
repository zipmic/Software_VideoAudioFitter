"""Test af kernen: lydanalyse, projektmodel og eksport.

Kan køres direkte (python tests/test_core.py) eller med pytest.
Testmaterialet laves med ffmpeg, så der skal ikke ligge filer i repoet.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from videofitter import audio, media, render  # noqa: E402
from videofitter.project import FILL_FREEZE, FILL_SLOW, Project  # noqa: E402

BEAT = 0.5  # testnummeret har et slag hvert halve sekund = 120 BPM


def make_media(folder: str) -> dict[str, str]:
    ffmpeg = media.ffmpeg_path()
    music = os.path.join(folder, "musik.mp3")
    long_clip = os.path.join(folder, "lang.mp4")
    short_clip = os.path.join(folder, "kort.mp4")
    media.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
               f"aevalsrc='0.7*sin(2*PI*180*t)*exp(-14*mod(t,{BEAT}))"
               f"+0.25*sin(2*PI*55*t)':d=20:s=44100", "-ac", "2", music])
    media.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
               "testsrc2=size=1280x720:rate=30:duration=10", "-pix_fmt", "yuv420p", long_clip])
    media.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
               "testsrc2=size=640x480:rate=25:duration=3", "-pix_fmt", "yuv420p", short_clip])
    return {"music": music, "long": long_clip, "short": short_clip}


def test_probe(files):
    info = media.probe(files["music"])
    assert 19.5 < info.duration < 20.5
    assert info.has_audio and not info.has_video, "album-cover må ikke tælle som video"

    video = media.probe(files["long"])
    assert 9.5 < video.duration < 10.5
    assert (video.width, video.height) == (1280, 720)
    assert 29 < video.fps < 31


def test_beats(files):
    result = audio.analyse(files["music"])
    assert 118 < result.bpm < 122, f"forkert tempo: {result.bpm}"
    assert len(result.beats) > 30
    error = [abs(b - round(b / BEAT) * BEAT) for b in result.beats]
    assert max(error) < 0.03, f"beatet driver: {max(error) * 1000:.0f} ms"

    # Snap flytter til nærmeste slag, men kun hvis det er tæt på
    assert abs(audio.snap_to_beat(2.03, result.beats) - 2.0) < 0.02
    assert audio.snap_to_beat(2.30, result.beats) == 2.30


def test_cuts_and_assignments(files):
    project = Project()
    project.set_audio(files["music"], 20.0)
    assert project.segment_count == 1

    for time in (5.0, 10.0, 15.0):
        assert project.add_cut(time) is not None
    assert project.segment_count == 4
    assert project.add_cut(10.02) is None, "må ikke sætte to klip oven i hinanden"

    segments = project.segments()
    assert [round(s.duration, 2) for s in segments] == [5.0, 5.0, 5.0, 5.0]

    project.add_sources([files["long"], files["short"]])
    project.auto_assign()
    assert [a.source for a in project.assignments] == [0, 1, None, None]
    assert project.unused_sources() == []

    # Et nyt klippunkt må ikke rykke rundt på de videoer der allerede ligger der
    project.add_cut(2.5)
    assert [a.source for a in project.assignments] == [0, None, 1, None, None]
    project.remove_cut(0)
    assert [a.source for a in project.assignments] == [0, 1, None, None]


def test_in_point_limits(files):
    project = Project()
    project.set_audio(files["music"], 20.0)
    for time in (5.0, 10.0, 15.0):
        project.add_cut(time)
    project.add_sources([files["long"], files["short"]])
    project.assign(0, 0)  # 10 sek. video i et 5 sek. klip
    assert project.max_in_point(0) == 5.0

    project.assignments[0].in_point = 12.0
    project.fit_in_point(0)
    assert project.assignments[0].in_point == 5.0, "start må ikke komme forbi enden"
    assert project.segment_status(0)[0] == "ok"

    project.center_in_point(0)
    assert abs(project.assignments[0].in_point - 2.5) < 0.01

    project.assign(1, 1)  # 3 sek. video i et 5 sek. klip
    assert project.max_in_point(1) == 0.0
    assert project.segment_status(1)[0] == "short"

    # Trækkes klippunktet efter stykket til venstre, bliver det kort nok
    # til den 3 sekunders video, og advarslen forsvinder
    project.move_cut(1, 7.5)
    project.fit_all_in_points()
    assert round(project.segments()[1].duration, 2) == 2.5
    assert project.segment_status(1)[0] == "ok"


def test_save_load(files, folder):
    project = Project()
    project.set_audio(files["music"], 20.0)
    project.add_cut(7.0)
    project.add_sources([files["long"]])
    project.assign(0, 0)
    project.assignments[0].in_point = 3.0
    path = os.path.join(folder, "projekt.vafit")
    project.save(path)

    loaded = Project.load(path)
    assert loaded.cuts == project.cuts
    assert loaded.assignments[0].source == 0
    assert loaded.assignments[0].in_point == 3.0
    assert loaded.sources[0].duration == project.sources[0].duration
    assert loaded.missing_files() == []


def test_render(files, folder):
    project = Project()
    project.set_audio(files["music"], 20.04)
    for time in (5.0, 10.0, 15.0):
        project.add_cut(time)
    project.add_sources([files["long"], files["short"], files["short"]])
    project.auto_assign()
    project.assignments[0].in_point = 4.0   # starter 4 sek. inde i den lange video
    project.assignments[1].fill = FILL_SLOW    # 3 sek. video strækkes til 5
    project.assignments[2].fill = FILL_FREEZE  # 3 sek. video + frosset billede
    # Segment 4 har ingen video og skal blive sort

    output = os.path.join(folder, "faerdig.mp4")
    settings = render.suggest_settings(project, output)
    settings.quality = "Hurtig"
    settings.fade_out = 1.5
    assert (settings.width, settings.height) == (1280, 720)

    steps = []
    renderer = render.Renderer(project, settings,
                               on_progress=lambda frac, text: steps.append(frac))
    renderer.run()

    assert os.path.isfile(output)
    result = media.probe(output)
    assert abs(result.duration - project.total_duration) < 0.3, result.duration
    assert (result.width, result.height) == (1280, 720)
    assert result.has_audio, "musikken mangler i den færdige fil"
    assert steps and max(steps) >= 0.99


def test_music_range(files):
    project = Project()
    project.set_audio(files["music"], 20.0)
    project.add_cut(5.0)
    project.add_cut(15.0)
    project.set_range(4.0, 16.0)
    assert project.cuts == [5.0, 15.0]
    assert project.total_duration == 12.0
    assert [round(s.duration, 2) for s in project.segments()] == [1.0, 10.0, 1.0]

    project.set_range(6.0, 16.0)
    assert project.cuts == [15.0], "klippunkter uden for udsnittet fjernes"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vafit_test_") as folder:
        files = make_media(folder)
        tests = [
            ("probe", lambda: test_probe(files)),
            ("beats", lambda: test_beats(files)),
            ("klippunkter", lambda: test_cuts_and_assignments(files)),
            ("start i video", lambda: test_in_point_limits(files)),
            ("gem/åbn", lambda: test_save_load(files, folder)),
            ("udsnit af musik", lambda: test_music_range(files)),
            ("eksport", lambda: test_render(files, folder)),
        ]
        failed = 0
        for name, test in tests:
            try:
                test()
                print(f"  ok    {name}")
            except AssertionError as error:
                failed += 1
                print(f"  FEJL  {name}: {error}")
        print("Alle tests bestået" if not failed else f"{failed} test(s) fejlede")
        return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())


# ---- pytest-varianter (bruger samme testmateriale via en fixture) ----------
try:
    import pytest

    @pytest.fixture(scope="session")
    def folder():
        with tempfile.TemporaryDirectory(prefix="vafit_test_") as path:
            yield path

    @pytest.fixture(scope="session")
    def files(folder):
        return make_media(folder)

except ImportError:  # pytest behøver ikke være installeret
    pass
