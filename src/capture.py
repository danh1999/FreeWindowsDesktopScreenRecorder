"""Screen capture.

ScreenCapture grabs a whole monitor (dxcam = DirectX Desktop Duplication, with
mss as the fallback). RegionCapture grabs any rectangle of the desktop with
mss - used for "active program" / "specific window" recording.

dxcam instances can't be safely released and recreated in the same process, so
monitor captures are cached for the lifetime of the app (get_screen_capture).

Neither backend includes the OS mouse cursor; overlay.py draws one.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np


def list_monitors() -> List[Tuple[int, int, int, int]]:
    """[(left, top, width, height)] for each physical monitor."""
    try:
        import mss

        with mss.mss() as sct:
            return [(m["left"], m["top"], m["width"], m["height"]) for m in sct.monitors[1:]]
    except Exception:  # noqa: BLE001
        return [(0, 0, 1920, 1080)]


class ScreenCapture:
    def __init__(self, monitor_index: int = 0):
        self.monitor_index = monitor_index
        self._backend: Optional[str] = None
        self._impl = None
        self._last: Optional[np.ndarray] = None
        mons = list_monitors()
        idx = monitor_index if 0 <= monitor_index < len(mons) else 0
        self.left, self.top, self.width, self.height = mons[idx]
        self._init_backend()

    def _init_backend(self) -> None:
        try:
            import dxcam

            cam = dxcam.create(output_idx=self.monitor_index, output_color="BGR")
            if cam is None:
                raise RuntimeError("dxcam.create returned None")
            frame = None
            for _ in range(50):
                frame = cam.grab()
                if frame is not None:
                    break
                time.sleep(0.01)
            if frame is None:
                raise RuntimeError("dxcam produced no frames")
            h, w = frame.shape[:2]
            if (w, h) != (self.width, self.height):
                # Monitor ordering differs between dxcam and mss; trust dxcam size.
                self.width, self.height = w, h
            self._impl = cam
            self._backend = "dxcam"
            self._last = frame
            return
        except Exception as exc:  # noqa: BLE001
            print(f"[capture] dxcam unavailable ({exc}); using mss")

        import mss

        self._impl = mss.mss()
        self._backend = "mss"
        self._mon = {"left": self.left, "top": self.top, "width": self.width, "height": self.height}

    @property
    def backend(self) -> str:
        return self._backend or "none"

    def grab(self) -> np.ndarray:
        if self._backend == "dxcam":
            frame = self._impl.grab()
            if frame is None:
                frame = self._last
            else:
                self._last = frame
            if frame is None:
                frame = np.zeros((self.height, self.width, 3), np.uint8)
            return frame
        raw = self._impl.grab(self._mon)
        frame = np.asarray(raw)[:, :, :3]
        self._last = frame
        return frame


class RegionCapture:
    """Grab an arbitrary desktop rectangle (thread-local mss instance)."""

    def __init__(self) -> None:
        self._local = threading.local()

    def _sct(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss

            sct = mss.mss()
            self._local.sct = sct
        return sct

    def grab(self, rect: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
        l, t, r, b = rect
        if r - l < 2 or b - t < 2:
            return None
        raw = self._sct().grab({"left": l, "top": t, "width": r - l, "height": b - t})
        return np.asarray(raw)[:, :, :3]


_cache: Dict[int, ScreenCapture] = {}
_cache_lock = threading.Lock()


def get_screen_capture(monitor_index: int) -> ScreenCapture:
    with _cache_lock:
        cap = _cache.get(monitor_index)
        if cap is None:
            cap = ScreenCapture(monitor_index)
            _cache[monitor_index] = cap
        return cap


def release_all() -> None:
    with _cache_lock:
        for cap in _cache.values():
            try:
                if cap.backend == "dxcam":
                    cap._impl.release()
                elif cap.backend == "mss":
                    cap._impl.close()
            except Exception:  # noqa: BLE001
                pass
        _cache.clear()
