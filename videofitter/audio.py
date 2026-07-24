"""Lydanalyse: waveform til visning og automatisk beat-detektion."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import media

SAMPLE_RATE = 22050
ENVELOPE_RES = 400  # punkter pr. sekund i waveformen
HOP = 512
N_FFT = 1024


@dataclass
class AudioAnalysis:
    path: str
    duration: float
    envelope: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    envelope_res: int = ENVELOPE_RES
    bpm: float = 0.0
    beats: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))


def decode_mono(path: str, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Afkod lydfilen til et mono float-array."""
    cmd = [
        media.ffmpeg_path(), "-v", "error", "-i", path,
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-f", "f32le", "-",
    ]
    proc = media.run(cmd)
    if not proc.stdout:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"Kunne ikke læse lyden fra filen.\n{err[:400]}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def build_envelope(samples: np.ndarray, sample_rate: int, res: int = ENVELOPE_RES) -> np.ndarray:
    """Maks-amplitude pr. lille tidsvindue - grundlaget for waveform-tegningen."""
    step = max(1, sample_rate // res)
    usable = (len(samples) // step) * step
    if usable == 0:
        return np.zeros(0, dtype=np.float32)
    blocks = np.abs(samples[:usable]).reshape(-1, step)
    env = blocks.max(axis=1)
    peak = float(env.max()) if len(env) else 0.0
    if peak > 0:
        env = env / peak
    return env.astype(np.float32)


def onset_envelope(samples: np.ndarray, sample_rate: int) -> tuple[np.ndarray, float]:
    """Spectral flux - hvor meget lyden 'ændrer sig', dvs. hvor slagene ligger."""
    if len(samples) < N_FFT * 4:
        return np.zeros(0, dtype=np.float32), sample_rate / HOP

    window = np.hanning(N_FFT).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP]
    flux = np.zeros(len(frames), dtype=np.float32)

    prev = None
    chunk = 512  # bearbejd i bidder så vi ikke bruger unødigt meget hukommelse
    for start in range(0, len(frames), chunk):
        block = frames[start : start + chunk] * window
        spec = np.abs(np.fft.rfft(block, axis=1)).astype(np.float32)
        spec = np.log1p(spec * 8.0)
        if prev is not None:
            spec = np.vstack([prev, spec])
        diff = np.diff(spec, axis=0)
        values = np.maximum(diff, 0.0).sum(axis=1)
        first = start if prev is not None else start + 1
        flux[first : first + len(values)] = values
        prev = spec[-1:]

    # Træk et glidende gennemsnit fra, så stille og høje passager vægtes ens
    win = 16
    kernel = np.ones(win, dtype=np.float32) / win
    baseline = np.convolve(flux, kernel, mode="same")
    flux = np.maximum(flux - baseline, 0.0)
    top = float(flux.max()) if len(flux) else 0.0
    if top > 0:
        flux /= top
    return flux, sample_rate / HOP


def estimate_tempo(flux: np.ndarray, frame_rate: float,
                   bpm_min: float = 60.0, bpm_max: float = 200.0) -> tuple[float, float]:
    """Find tempoet via autokorrelation. Returnerer (bpm, periode i frames)."""
    if len(flux) < 64:
        return 0.0, 0.0

    signal = flux - flux.mean()
    corr = np.correlate(signal, signal, mode="full")[len(signal) - 1 :]
    # Del med antallet af overlappende punkter, ellers trækker lange lag nedad
    overlap = np.maximum(len(signal) - np.arange(len(corr)), 1)
    corr = corr / overlap
    lags = np.arange(len(corr), dtype=np.float64)
    with np.errstate(divide="ignore"):
        bpm = 60.0 * frame_rate / np.maximum(lags, 1e-9)

    valid = (bpm >= bpm_min) & (bpm <= bpm_max) & (lags >= 2)
    if not valid.any():
        return 0.0, 0.0

    # Vægt mod almindelige tempoer, så vi ikke rammer halv/dobbelt tempo
    prior = np.exp(-0.5 * (np.log2(np.maximum(bpm, 1e-9) / 120.0) / 0.8) ** 2)
    score = np.where(valid, corr * prior, -np.inf)
    peak = int(np.argmax(score))

    # Forfin med parabel gennem naboerne (giver et tempo mellem hele frames)
    period = float(peak)
    if 0 < peak < len(corr) - 1:
        y0, y1, y2 = corr[peak - 1], corr[peak], corr[peak + 1]
        denom = y0 - 2 * y1 + y2
        if denom != 0:
            period += float(np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5))
    if period <= 0:
        return 0.0, 0.0
    return 60.0 * frame_rate / period, period


def find_beats(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[float, np.ndarray]:
    """Find tempo og et beat-gitter hen over hele nummeret."""
    flux, frame_rate = onset_envelope(samples, sample_rate)
    bpm, period = estimate_tempo(flux, frame_rate)
    if bpm <= 0 or period <= 0:
        return 0.0, np.zeros(0)

    period, phase = refine_grid(flux, period)
    if period <= 0:
        return 0.0, np.zeros(0)

    # Et onset opdages først når det er nået ind i analysevinduet, så
    # tidspunkterne skal rykkes en smule frem for at ramme slaget.
    latency = (N_FFT - HOP) / sample_rate
    beat_frames = np.arange(phase, len(flux) - 1, period)
    beats = beat_frames * HOP / sample_rate + latency
    bpm = 60.0 * (sample_rate / HOP) / period
    return bpm, beats[beats >= 0]


def refine_grid(flux: np.ndarray, period: float) -> tuple[float, float]:
    """Finjustér tempo og placering, så gitteret ikke driver hen over nummeret.

    Autokorrelationen rammer tempoet inden for et par procent. Et halvt
    procent forkert tempo flytter de sidste slag i et 3-minutters nummer
    næsten et helt sekund, så vi prøver os frem omkring det grove bud.
    """
    frames = np.arange(len(flux), dtype=np.float64)

    def search(centre, span, step, phase_centre=None, phase_step=0.2):
        best = (centre, phase_centre or 0.0, -1.0)
        for candidate in centre * np.arange(1.0 - span, 1.0 + span + 1e-9, step):
            if candidate < 2:
                continue
            if phase_centre is None:
                phases = np.arange(0.0, candidate, phase_step)
            else:
                phases = np.arange(phase_centre - 1.0, phase_centre + 1.0, phase_step)
            for phase in phases:
                positions = np.arange(max(phase, 0.0), len(flux) - 1, candidate)
                if len(positions) < 2:
                    continue
                score = float(np.interp(positions, frames, flux).mean())
                if score > best[2]:
                    best = (float(candidate), float(phase), score)
        return best

    coarse = search(period, 0.06, 0.003)
    fine = search(coarse[0], 0.004, 0.0004, phase_centre=coarse[1], phase_step=0.05)
    return fit_to_onsets(flux, fine[0], max(0.0, fine[1]))


def fit_to_onsets(flux: np.ndarray, period: float, phase: float) -> tuple[float, float]:
    """Ret gitteret ind efter de slag der faktisk kan måles i lyden.

    Hvert punkt i gitteret trækkes hen på det nærmeste tydelige onset, og
    derefter lægges en ret linje gennem punkterne. Så passer både tempoet og
    placeringen, også i slutningen af et langt nummer.
    """
    grid = np.arange(phase, len(flux) - 1, period)
    if len(grid) < 4:
        return period, phase

    window = max(1, int(round(period * 0.25)))
    limit = float(np.mean(flux)) * 0.75
    numbers, times = [], []
    for k, centre in enumerate(grid):
        low = int(max(0, round(centre) - window))
        high = int(min(len(flux), round(centre) + window + 1))
        if high - low < 3:
            continue
        window_flux = flux[low:high]
        peak = int(np.argmax(window_flux))
        if window_flux[peak] < limit:
            continue  # her er ikke noget tydeligt slag - spring over
        position = low + peak
        if 0 < peak < len(window_flux) - 1:
            y0, y1, y2 = window_flux[peak - 1], window_flux[peak], window_flux[peak + 1]
            denom = y0 - 2 * y1 + y2
            if denom != 0:
                position += float(np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5))
        numbers.append(k)
        times.append(position)

    if len(numbers) < 4:
        return period, phase
    slope, intercept = np.polyfit(np.array(numbers, dtype=float),
                                  np.array(times, dtype=float), 1)
    if not (period * 0.9 < slope < period * 1.1):
        return period, phase
    return float(slope), float(intercept)


def analyse(path: str, duration: float = 0.0, detect_beats: bool = True) -> AudioAnalysis:
    samples = decode_mono(path)
    envelope = build_envelope(samples, SAMPLE_RATE)
    if duration <= 0:
        duration = len(samples) / SAMPLE_RATE
    result = AudioAnalysis(path=path, duration=duration, envelope=envelope)
    if detect_beats:
        try:
            result.bpm, result.beats = find_beats(samples)
        except Exception:
            result.bpm, result.beats = 0.0, np.zeros(0)
    return result


def snap_to_beat(time: float, beats: np.ndarray, tolerance: float = 0.12) -> float:
    """Ryk et klippunkt til nærmeste beat, hvis der er et tæt nok på."""
    if beats is None or len(beats) == 0:
        return time
    idx = int(np.argmin(np.abs(beats - time)))
    return float(beats[idx]) if abs(beats[idx] - time) <= tolerance else time
