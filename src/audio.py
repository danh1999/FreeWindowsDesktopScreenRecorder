"""Microphone and computer-sound capture (Windows + macOS) via `soundcard`.

Each source records to its own WAV file on a background thread. Audio is kept
in step with the video by comparing samples written against the recorder's
wall clock (pauses excluded): gaps, e.g. a slow device start or silent
loopback periods where Windows delivers no data, are filled with silence.
After recording, recorder.py mixes the WAVs into the MP4(s) with ffmpeg.

Computer sound:
  * Windows: records "what you hear" from the current default output
    (speakers or headphones) using WASAPI loopback - nothing to install.
  * macOS: needs a loopback input device such as the free BlackHole driver;
    pick it in the panel.
"""

from __future__ import annotations

import sys
import threading
import warnings
import wave
from typing import Callable, List, Optional

import numpy as np

SR = 48000
CHUNK = SR // 50  # 20 ms

IS_MAC = sys.platform == "darwin"


def _sc():
    warnings.filterwarnings("ignore", module="soundcard")
    import soundcard  # imported lazily: slow and platform-specific

    return soundcard


def list_microphones() -> List[str]:
    try:
        return [m.name for m in _sc().all_microphones(include_loopback=False)]
    except Exception:  # noqa: BLE001
        return []


def default_microphone() -> str:
    try:
        return _sc().default_microphone().name
    except Exception:  # noqa: BLE001
        return ""


def mac_loopback_candidates() -> List[str]:
    keys = ("blackhole", "loopback", "soundflower", "background music", "aggregate")
    return [n for n in list_microphones() if any(k in n.lower() for k in keys)]


def system_audio_supported() -> bool:
    return not IS_MAC or bool(mac_loopback_candidates())


class AudioCapture:
    """Record one source to a WAV file, in sync with `clock()` (seconds)."""

    def __init__(self, kind: str, device: str, clock: Callable[[], float],
                 paused: Callable[[], bool]):
        self.kind = kind          # "mic" or "system"
        self.device = device      # device name; "" = default
        self.clock = clock
        self.paused = paused
        self.path = ""
        self.error = ""
        self.channels = 1 if kind == "mic" else 2
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._final_seconds: Optional[float] = None
        self._written = 0
        self.peak = 0.0           # last level 0..1, for a meter

    # -- device lookup ----------------------------------------------------
    def _open_device(self):
        sc = _sc()
        if self.kind == "system" and not IS_MAC:
            speaker = sc.default_speaker()
            return sc.get_microphone(id=str(speaker.name), include_loopback=True)
        name = self.device
        if self.kind == "system" and IS_MAC and not name:
            cands = mac_loopback_candidates()
            if not cands:
                raise RuntimeError("install BlackHole to record computer sound on a Mac")
            name = cands[0]
        if name:
            for m in sc.all_microphones(include_loopback=False):
                if m.name == name:
                    return m
        return sc.default_microphone()

    # -- lifecycle --------------------------------------------------------
    def start(self, path: str) -> None:
        self.path = path
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"audio-{self.kind}")
        self._thread.start()

    def stop(self, final_seconds: float) -> Optional[str]:
        """Stop, pad to `final_seconds`, and return the WAV path (None on failure)."""
        self._final_seconds = final_seconds
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        return self.path if (not self.error and self._written > 0) else None

    def _run(self) -> None:
        if sys.platform == "win32":
            try:  # make sure this thread can use COM (WASAPI)
                import ctypes

                ctypes.windll.ole32.CoInitializeEx(None, 0)
            except Exception:  # noqa: BLE001
                pass
        wav = None
        try:
            dev = self._open_device()
            wav = wave.open(self.path, "wb")
            wav.setnchannels(self.channels)
            wav.setsampwidth(2)
            wav.setframerate(SR)
            with dev.recorder(samplerate=SR, channels=self.channels, blocksize=CHUNK) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=CHUNK)
                    if self.paused():
                        continue
                    self._write_synced(wav, data)
            final = self._final_seconds if self._final_seconds is not None else self.clock()
            self._pad_to(wav, int(final * SR))
        except Exception as exc:  # noqa: BLE001
            self.error = f"{'Microphone' if self.kind == 'mic' else 'Computer sound'}: {exc}"
            print(f"[audio] {self.error}")
        finally:
            if wav is not None:
                try:
                    wav.close()
                except Exception:  # noqa: BLE001
                    pass

    # -- sync helpers -----------------------------------------------------
    def _write(self, wav, samples: np.ndarray) -> None:
        if samples.size == 0:
            return
        pcm = np.clip(samples, -1.0, 1.0)
        self.peak = float(np.abs(pcm).max()) if pcm.size else 0.0
        wav.writeframes((pcm * 32767).astype("<i2").tobytes())
        self._written += len(samples)

    def _pad_to(self, wav, target: int) -> None:
        missing = target - self._written
        if missing > 0:
            self._write(wav, np.zeros((missing, self.channels), np.float32))
            self.peak = 0.0

    def _write_synced(self, wav, data: np.ndarray) -> None:
        if data.ndim == 1:
            data = data[:, None]
        if data.shape[1] != self.channels:
            data = (data.mean(axis=1, keepdims=True) if self.channels == 1
                    else np.repeat(data[:, :1], self.channels, axis=1))
        n = len(data)
        should_start = int(self.clock() * SR) - n
        drift = should_start - self._written
        if drift > SR * 0.08:          # we're behind real time: insert silence
            self._pad_to(wav, should_start)
        elif drift < -SR * 0.25:       # well ahead: drop the oldest part of this chunk
            data = data[min(n, -drift - int(SR * 0.05)):]
        self._write(wav, data.astype(np.float32, copy=False))
