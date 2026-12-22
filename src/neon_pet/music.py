"""Real-time audio beat and BPM detector over PipeWire/PulseAudio monitor using NumPy."""

from __future__ import annotations

import os
import shutil
import threading
import subprocess
from collections import deque
from dataclasses import dataclass

import numpy as np
from PyQt6.QtCore import QThread
from PyQt6.QtCore import pyqtSignal

SAMPLE_RATE = 16000
WINDOW_SIZE = 512
HOP_SIZE = 256
FLUX_FPS = SAMPLE_RATE / HOP_SIZE
HISTORY_FRAMES = 250
EVAL_INTERVAL_HOPS = 32
MIN_BPM = 70.0
MAX_BPM = 185.0
MIN_RMS = 0.008
MIN_AUTOCORR_NORM = 0.22
MIN_PEAK_TO_MEDIAN = 2.1
START_HITS_REQUIRED = 2
STOP_MISSES_REQUIRED = 6


@dataclass(frozen=True)
class BeatAnalysis:
    """Single periodic evaluation of the sliding audio onset buffer."""

    has_beat: bool
    bpm: float
    strength: float
    rms: float


def bpm_to_rave_step_ms(bpm: float) -> int:
    """Convert an estimated BPM into a half-beat rave animation step duration in milliseconds."""
    if bpm <= 0.0:
        return 175
    half_beat_ms = int(round(60000.0 / bpm / 2.0))
    return max(110, min(260, half_beat_ms))


class BeatTracker:
    """Streaming spectral-flux + autocorrelation beat detector with start/stop hysteresis."""

    def __init__(self) -> None:
        self._window = np.hanning(WINDOW_SIZE).astype(np.float32)
        freqs = np.fft.rfftfreq(WINDOW_SIZE, d=1.0 / SAMPLE_RATE)
        self._band_weights = np.zeros_like(freqs, dtype=np.float32)
        self._band_weights[(freqs >= 40.0) & (freqs <= 300.0)] = 1.0
        self._band_weights[(freqs > 300.0) & (freqs <= 2500.0)] = 0.35

        self._pcm_ring = np.zeros(WINDOW_SIZE, dtype=np.float32)
        self._prev_mag = np.zeros(len(freqs), dtype=np.float32)
        self._flux_history: deque[float] = deque(maxlen=HISTORY_FRAMES)
        self._rms_history: deque[float] = deque(maxlen=HISTORY_FRAMES)
        self._bpm_history: deque[float] = deque(maxlen=4)
        self._hop_count = 0

        self._hits = 0
        self._misses = 0
        self._is_dancing = False
        self._current_bpm = 0.0

    @property
    def is_dancing(self) -> bool:
        """Whether hysteresis currently considers rhythmic music active."""
        return self._is_dancing

    @property
    def current_bpm(self) -> float:
        """Smoothed BPM estimate while dancing, or 0.0 when idle."""
        return self._current_bpm

    def feed_samples(self, samples: np.ndarray) -> BeatAnalysis | None:
        """
        Ingest mono float32 samples in [-1, 1] and evaluate beat state periodically.

        Args:
            samples: 1D float32 audio chunk.

        Returns:
            BeatAnalysis whenever an evaluation boundary is crossed, else None.
        """
        latest: BeatAnalysis | None = None
        total = len(samples)
        offset = 0
        while offset + HOP_SIZE <= total:
            hop = samples[offset : offset + HOP_SIZE]
            offset += HOP_SIZE
            self._process_hop(hop)
            self._hop_count += 1
            if self._hop_count % EVAL_INTERVAL_HOPS == 0 and len(self._flux_history) >= 120:
                latest = self.evaluate()
        return latest

    def _process_hop(self, hop: np.ndarray) -> None:
        self._pcm_ring[:-HOP_SIZE] = self._pcm_ring[HOP_SIZE:]
        self._pcm_ring[-HOP_SIZE:] = hop

        rms = float(np.sqrt(np.mean(hop * hop)))
        self._rms_history.append(rms)

        spectrum = np.abs(np.fft.rfft(self._pcm_ring * self._window))
        diff = np.maximum(0.0, spectrum - self._prev_mag)
        self._prev_mag = spectrum
        flux = float(np.dot(diff, self._band_weights))
        self._flux_history.append(flux)

    def evaluate(self) -> BeatAnalysis:
        """Evaluate current sliding flux window and update dancing hysteresis."""
        recent_rms = float(np.mean(list(self._rms_history)[-EVAL_INTERVAL_HOPS:]))
        if recent_rms < MIN_RMS or len(self._flux_history) < 120:
            self._update_hysteresis(False, 0.0)
            return BeatAnalysis(has_beat=False, bpm=0.0, strength=0.0, rms=recent_rms)

        flux = np.array(self._flux_history, dtype=np.float32)
        flux = flux - float(np.mean(flux))
        energy = float(np.dot(flux, flux))
        if energy <= 1e-9:
            self._update_hysteresis(False, 0.0)
            return BeatAnalysis(has_beat=False, bpm=0.0, strength=0.0, rms=recent_rms)

        min_lag = max(1, int(round(FLUX_FPS * 60.0 / MAX_BPM)))
        max_lag = min(len(flux) // 2, int(round(FLUX_FPS * 60.0 / MIN_BPM)))
        if max_lag <= min_lag:
            self._update_hysteresis(False, 0.0)
            return BeatAnalysis(has_beat=False, bpm=0.0, strength=0.0, rms=recent_rms)

        corrs = np.empty(max_lag - min_lag + 1, dtype=np.float32)
        for idx, lag in enumerate(range(min_lag, max_lag + 1)):
            corrs[idx] = float(np.dot(flux[:-lag], flux[lag:])) / energy

        best_idx = int(np.argmax(corrs))
        best_lag = min_lag + best_idx
        best_norm = float(corrs[best_idx])

        half_lag = int(round(best_lag / 2.0))
        lo = max(min_lag, half_lag - 1)
        hi = min(max_lag, half_lag + 1)
        if lo <= hi and half_lag >= min_lag:
            sub = corrs[lo - min_lag : hi - min_lag + 1]
            sub_idx = int(np.argmax(sub))
            half_norm = float(sub[sub_idx])
            if half_norm >= best_norm * 0.80:
                best_lag = lo + sub_idx
                best_norm = half_norm

        median_abs = float(np.median(np.abs(corrs))) + 1e-6
        peak_ratio = best_norm / median_abs

        bpm = float(FLUX_FPS * 60.0 / best_lag)
        has_beat = best_norm >= MIN_AUTOCORR_NORM and peak_ratio >= MIN_PEAK_TO_MEDIAN
        self._update_hysteresis(has_beat, bpm)
        return BeatAnalysis(has_beat=has_beat, bpm=bpm if has_beat else 0.0, strength=best_norm, rms=recent_rms)

    def _update_hysteresis(self, has_beat: bool, bpm: float) -> None:
        if has_beat:
            self._hits += 1
            self._misses = 0
            self._bpm_history.append(bpm)
            if self._hits >= START_HITS_REQUIRED:
                self._is_dancing = True
                self._current_bpm = float(np.median(self._bpm_history))
            return

        self._hits = 0
        if self._is_dancing:
            self._misses += 1
            if self._misses >= STOP_MISSES_REQUIRED:
                self._is_dancing = False
                self._current_bpm = 0.0
                self._bpm_history.clear()


class MusicBeatWorker(QThread):
    """Background thread streaming desktop audio monitor via `parec` into BeatTracker."""

    beat_state_changed = pyqtSignal(bool, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None

    def stop(self) -> None:
        """Signal the capture loop to exit and terminate `parec`."""
        self._stop_event.set()
        proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass

    def run(self) -> None:
        """Stream 16 kHz mono PCM from `@DEFAULT_MONITOR@` and emit beat transitions."""
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or not shutil.which("parec"):
            return

        tracker = BeatTracker()
        last_emitted_dancing = False
        last_emitted_bpm = 0.0
        chunk_bytes = HOP_SIZE * 2 * 4

        try:
            proc = subprocess.Popen(
                [
                    "parec",
                    "--format=s16le",
                    f"--rate={SAMPLE_RATE}",
                    "--channels=1",
                    "--latency-msec=40",
                    "-d",
                    "@DEFAULT_MONITOR@",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self._proc = proc
        except OSError:
            return

        try:
            stdout = proc.stdout
            if stdout is None:
                return

            while not self._stop_event.is_set():
                raw = stdout.read(chunk_bytes)
                if not raw:
                    break

                usable = len(raw) - (len(raw) % 2)
                if usable <= 0:
                    continue

                samples = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32) / 32768.0
                result = tracker.feed_samples(samples)
                if result is None:
                    continue

                dancing = tracker.is_dancing
                bpm = tracker.current_bpm
                bpm_shifted = dancing and abs(bpm - last_emitted_bpm) >= 8.0
                if dancing != last_emitted_dancing or bpm_shifted:
                    last_emitted_dancing = dancing
                    last_emitted_bpm = bpm
                    self.beat_state_changed.emit(dancing, bpm)
        finally:
            self._proc = None
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError):
                pass
