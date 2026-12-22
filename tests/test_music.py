"""Tests for real-time spectral-flux beat detection, BPM estimation, and music-dance integration."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PyQt6.QtWidgets import QApplication

from neon_pet.pet import VALID_POSES
from neon_pet.pet import NeonPetWindow
from neon_pet.music import SAMPLE_RATE
from neon_pet.music import BeatTracker
from neon_pet.music import bpm_to_rave_step_ms
from neon_pet.paths import ENV_DATA_DIR


def _make_kick_track(bpm: float, duration_s: float = 5.0) -> np.ndarray:
    """Synthesize a clean periodic bass kick drum track at `bpm`."""
    n = int(SAMPLE_RATE * duration_s)
    audio = np.zeros(n, dtype=np.float32)
    period = int(round(SAMPLE_RATE * 60.0 / bpm))
    kick_len = int(SAMPLE_RATE * 0.09)
    t = np.arange(kick_len, dtype=np.float32) / SAMPLE_RATE
    freq = 140.0 * np.exp(-t * 18.0) + 48.0
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    kick = (0.75 * np.sin(phase) * np.exp(-t * 28.0)).astype(np.float32)

    for pos in range(0, n - kick_len, period):
        audio[pos : pos + kick_len] += kick
    return np.clip(audio, -1.0, 1.0)


def _make_sprite_dir(tmp_path: Path) -> Path:
    sprites_dir = tmp_path / "sprites"
    sprites_dir.mkdir(parents=True, exist_ok=True)
    for pose in VALID_POSES:
        Image.new("RGBA", (80, 120), (80, 40, 120, 255)).save(sprites_dir / f"{pose}.png")
    return sprites_dir


def test_beat_tracker_detects_128_bpm_music_and_stops_on_silence() -> None:
    tracker = BeatTracker()
    track = _make_kick_track(128.0, duration_s=5.5)
    tracker.feed_samples(track)

    assert tracker.is_dancing
    assert 120.0 <= tracker.current_bpm <= 136.0

    silence = np.zeros(SAMPLE_RATE * 4, dtype=np.float32)
    tracker.feed_samples(silence)
    assert not tracker.is_dancing
    assert tracker.current_bpm == 0.0


def test_beat_tracker_detects_174_bpm_dnb() -> None:
    tracker = BeatTracker()
    track = _make_kick_track(174.0, duration_s=5.5)
    tracker.feed_samples(track)

    assert tracker.is_dancing
    assert 164.0 <= tracker.current_bpm <= 184.0


def test_beat_tracker_rejects_silence_and_white_noise() -> None:
    tracker_silence = BeatTracker()
    tracker_silence.feed_samples(np.zeros(SAMPLE_RATE * 5, dtype=np.float32))
    assert not tracker_silence.is_dancing

    rng = np.random.default_rng(42)
    noise = (rng.normal(0.0, 0.12, SAMPLE_RATE * 5)).astype(np.float32)
    tracker_noise = BeatTracker()
    tracker_noise.feed_samples(noise)
    assert not tracker_noise.is_dancing


def test_bpm_to_rave_step_ms_bounds() -> None:
    assert bpm_to_rave_step_ms(128.0) == 234
    assert bpm_to_rave_step_ms(174.0) == 172
    assert bpm_to_rave_step_ms(300.0) == 110
    assert bpm_to_rave_step_ms(40.0) == 260


def test_pet_starts_and_stops_silent_rave_on_music_signal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    app = QApplication.instance() or QApplication([])
    pet = NeonPetWindow(sprites_dir=_make_sprite_dir(tmp_path), scale=1.0)

    pet._on_music_beat_state(True, 150.0)
    assert pet._music_dancing
    assert bool(pet._subroutine_steps)
    assert pet.bubble_text == ""
    assert pet._subroutine_steps[0].duration_ms == bpm_to_rave_step_ms(150.0)

    pet._on_music_beat_state(False, 0.0)
    assert not pet._music_dancing
    assert not pet._subroutine_steps
    pet.close()
    app.processEvents()
