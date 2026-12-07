"""Capture -> compose -> encode engine.

One background loop runs for the life of the app. Each frame it:
  1. works out the source rectangle (a monitor, the last-used program, or a
     chosen window),
  2. grabs it,
  3. renders the active output "tracks":
       - "full": the source at its own size (letter-boxed if a window resizes)
       - "reel": a 9:16 crop that follows the cursor, 1080x1920
  4. writes them to ffmpeg while recording, and/or shows the live preview.

The GUI / hotkeys never touch the encoders directly: they post requests that
the loop applies between frames, so there are no threading races.
Settings live on the shared Config object and are read every frame, so most
changes (overlays, preview, capture source) apply instantly.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np

import winutil
from camera import Camera
from capture import RegionCapture, get_screen_capture
from config import Config
from overlay import KeystrokeOverlay, MouseOverlay, draw_cursor

PREVIEW_TITLE = "Reel Recorder - preview"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _get_ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _cursor_pos() -> Tuple[int, int]:
    try:
        import win32api

        return win32api.GetCursorPos()
    except Exception:  # noqa: BLE001
        from pynput.mouse import Controller

        return tuple(int(v) for v in Controller().position)  # type: ignore[return-value]


def _even(v: int) -> int:
    return max(2, int(v) // 2 * 2)


class Track:
    """One output file + its ffmpeg encoder."""

    def __init__(self, cfg: Config, name: str, width: int, height: int):
        self.cfg = cfg
        self.name = name
        self.width = width
        self.height = height
        self.proc: Optional[subprocess.Popen] = None
        self.path = ""
        self.frames = 0

    def open(self, path: str) -> None:
        self.path = path
        self.frames = 0
        cmd = [
            _get_ffmpeg_exe(), "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{self.width}x{self.height}", "-r", str(self.cfg.fps),
            "-i", "-", "-an",
            "-c:v", "libx264", "-preset", self.cfg.preset, "-crf", str(self.cfg.crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            path,
        ]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
        )

    def write(self, frame: np.ndarray) -> bool:
        if self.proc and self.proc.stdin:
            try:
                self.proc.stdin.write(frame.tobytes())
                self.frames += 1
                return True
            except (BrokenPipeError, OSError, ValueError):
                return False
        return False

    def close(self) -> None:
        if self.proc is not None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except Exception:  # noqa: BLE001
                self.proc.kill()
            self.proc = None


class Recorder:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.keys = KeystrokeOverlay(cfg)
        self.mouse = MouseOverlay(cfg)
        self.region = RegionCapture()
        self.tracker = winutil.ForegroundTracker()

        self.recording = False
        self.paused = False
        self.tracks: List[Track] = []
        self.last_files: List[str] = []
        self.error = ""
        self.source_label = ""
        self.on_event: Optional[Callable[[str], None]] = None  # GUI callback

        self._requests: List[str] = []
        self._req_lock = threading.Lock()
        self._locked_hwnd: Optional[int] = None
        self._window_hwnd: Optional[int] = None
        self._camera: Optional[Camera] = None
        self._last_src: Optional[np.ndarray] = None
        self._last_origin = (0, 0)
        self._win: Optional[str] = None
        self._rec_frames = 0
        self._frame_err = False

    # -- requests from GUI / hotkeys (thread-safe) ------------------------
    def request(self, what: str) -> None:
        with self._req_lock:
            self._requests.append(what)

    def toggle(self) -> None:
        self.request("toggle")

    def toggle_pause(self) -> None:
        self.request("pause")

    def toggle_preview(self) -> None:
        self.cfg.preview = not self.cfg.preview
        self._emit("preview")

    def set_window(self, hwnd: Optional[int]) -> None:
        self._window_hwnd = hwnd

    @property
    def elapsed(self) -> float:
        return self._rec_frames / max(1, self.cfg.fps)

    def _emit(self, what: str) -> None:
        if self.on_event:
            try:
                self.on_event(what)
            except Exception:  # noqa: BLE001
                pass

    # -- source selection -------------------------------------------------
    def _target_hwnd(self) -> Optional[int]:
        src = self.cfg.source
        if src == "active":
            if self.recording and winutil.is_window(self._locked_hwnd):
                return self._locked_hwnd
            return self.tracker.last
        if src == "window":
            if not winutil.is_window(self._window_hwnd):
                self._window_hwnd = winutil.find_window(self.cfg.window_title, self.cfg.window_exe)
            return self._window_hwnd
        return None

    def _grab_source(self) -> Tuple[Optional[np.ndarray], Tuple[int, int]]:
        """Return (BGR image, (screen_x, screen_y) of its top-left)."""
        if self.cfg.source == "screen":
            cap = get_screen_capture(self.cfg.monitor_index)
            self.source_label = f"Monitor {self.cfg.monitor_index + 1} ({cap.width}x{cap.height})"
            return cap.grab(), (cap.left, cap.top)

        hwnd = self._target_hwnd()
        if not hwnd:
            self.source_label = ("Click into the program you want to record"
                                 if self.cfg.source == "active" else "Chosen window not found")
            return None, (0, 0)
        if winutil.is_minimised(hwnd):
            self.source_label = "Window is minimised"
            return self._last_src, self._last_origin
        rect = winutil.window_rect(hwnd)
        img = self.region.grab(rect)
        if img is None:
            return self._last_src, self._last_origin
        title = winutil.window_title(hwnd) or winutil.window_exe(hwnd)
        self.source_label = f"{title[:60]} ({rect[2] - rect[0]}x{rect[3] - rect[1]})"
        return img, (rect[0], rect[1])

    # -- recording --------------------------------------------------------
    def _video_folder(self) -> str:
        folder = self.cfg.resolved_video_dir()
        if not os.path.isabs(folder):
            folder = os.path.join(os.path.expanduser("~"), folder)
        os.makedirs(folder, exist_ok=True)
        return folder

    def _path_for(self, track: Track, stamp: str, multi: bool) -> str:
        if self.cfg.output_path:
            if not multi:
                return self.cfg.output_path
            root, ext = os.path.splitext(self.cfg.output_path)
            return f"{root}_{track.name}{ext or '.mp4'}"
        name = f"{self.cfg.filename_prefix}_{stamp}"
        if multi:
            name += f"_{track.name}"
        return os.path.join(self._video_folder(), f"{name}.mp4")

    def _build_tracks(self, src_w: int, src_h: int) -> List[Track]:
        mode = self.cfg.mode if self.cfg.mode in ("full", "reel", "both") else "full"
        tracks: List[Track] = []
        if mode in ("reel", "both"):
            tracks.append(Track(self.cfg, "reel", self.cfg.out_width, self.cfg.out_height))
        if mode in ("full", "both"):
            fw = self.cfg.full_width or src_w
            fh = self.cfg.full_height or src_h
            # Keep within what x264 handles comfortably.
            if fw > 3840:
                fh, fw = int(fh * 3840 / fw), 3840
            tracks.append(Track(self.cfg, "full", _even(fw), _even(fh)))
        return tracks

    def _start(self) -> None:
        if self.recording:
            return
        if self.cfg.source == "active":
            self._locked_hwnd = self.tracker.poll()
        src, _ = self._grab_source()
        if src is None:
            self.error = "Nothing to record yet: " + (self.source_label or "no source")
            self._emit("error")
            return
        h, w = src.shape[:2]
        self.tracks = self._build_tracks(w, h)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        multi = len(self.tracks) > 1
        try:
            for t in self.tracks:
                t.open(self._path_for(t, stamp, multi))
                print(f"[recorder] RECORDING [{t.name}] {t.width}x{t.height} -> {t.path}")
        except Exception as exc:  # noqa: BLE001
            for t in self.tracks:
                t.close()
            self.tracks = []
            self.error = f"Could not start encoder: {exc}"
            self._emit("error")
            return
        self.error = ""
        self._rec_frames = 0
        self.paused = False
        self.recording = True
        self._emit("started")

    def _stop(self) -> None:
        if not self.recording:
            return
        self.recording = False
        self.paused = False
        self._locked_hwnd = None
        files = []
        for t in self.tracks:
            t.close()
            if t.frames:
                files.append(t.path)
            print(f"[recorder] stopped [{t.name}] {t.frames} frames -> {t.path}")
        self.tracks = []
        self.last_files = files
        self._emit("stopped")

    def _handle_requests(self) -> None:
        with self._req_lock:
            reqs, self._requests = self._requests, []
        for r in reqs:
            if r == "toggle":
                self._stop() if self.recording else self._start()
            elif r == "start":
                self._start()
            elif r == "stop":
                self._stop()
            elif r == "pause" and self.recording:
                self.paused = not self.paused
                self._emit("paused" if self.paused else "resumed")

    # -- rendering --------------------------------------------------------
    @staticmethod
    def _ui_scale(w: int, h: int) -> float:
        return max(0.55, min(2.0, min(w, h) / 1080.0))

    def _render_reel(self, src, origin, cx, cy) -> np.ndarray:
        h, w = src.shape[:2]
        if self._camera is None:
            self._camera = Camera(self.cfg, w, h)
        self._camera.set_source_size(w, h)
        ox, oy = origin
        x0, y0, x1, y1 = self._camera.update(cx - ox, cy - oy)
        crop = src[y0:y1, x0:x1]
        ow, oh = self.cfg.out_width, self.cfg.out_height
        out = cv2.resize(crop, (ow, oh), interpolation=cv2.INTER_LINEAR)
        sx = ow / max(1, x1 - x0)
        sy = oh / max(1, y1 - y0)
        self._draw_overlays(out, ox + x0, oy + y0, sx, sy, cx, cy)
        return out

    def _render_full(self, src, origin, cx, cy, size: Tuple[int, int]) -> np.ndarray:
        h, w = src.shape[:2]
        W, H = size
        if (w, h) == (W, H):
            out = src.copy()
            s, dx, dy = 1.0, 0, 0
        else:
            s = min(W / w, H / h)
            nw, nh = max(1, int(w * s)), max(1, int(h * s))
            out = np.zeros((H, W, 3), np.uint8)
            dx, dy = (W - nw) // 2, (H - nh) // 2
            interp = cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR
            out[dy:dy + nh, dx:dx + nw] = cv2.resize(src, (nw, nh), interpolation=interp)
        ox, oy = origin
        self._draw_overlays(out, ox - dx / s, oy - dy / s, s, s, cx, cy)
        return out

    def _draw_overlays(self, out, x0, y0, sx, sy, cx, cy) -> None:
        h, w = out.shape[:2]
        ui = self._ui_scale(w, h)
        if self.cfg.show_clicks or self.cfg.show_scrolls:
            self.mouse.draw(out, x0, y0, sx, sy, ui)
        if self.cfg.draw_cursor:
            px, py = (cx - x0) * sx, (cy - y0) * sy
            if 0 <= px < w and 0 <= py < h:
                draw_cursor(out, px, py, self.cfg.cursor_scale * max(0.7, min(1.5, ui)))
        self.keys.draw(out, ui)

    # -- preview ----------------------------------------------------------
    def _show_preview(self, frame: np.ndarray) -> None:
        if self._win is None:
            cv2.namedWindow(PREVIEW_TITLE, cv2.WINDOW_NORMAL)
            self._win = PREVIEW_TITLE
            hwnd = winutil.find_own_window(PREVIEW_TITLE)
            winutil.set_exclude_from_capture(hwnd, True)
        h, w = frame.shape[:2]
        ph = self.cfg.preview_height if h >= w else int(self.cfg.preview_height * 0.6)
        pw = max(1, int(ph * w / h))
        small = cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA)
        if self.recording and self.paused:
            label, color = "PAUSED", (60, 200, 255)
        elif self.recording:
            label, color = f"REC {int(self.elapsed) // 60:02d}:{int(self.elapsed) % 60:02d}", (60, 60, 255)
        else:
            label, color = "preview (not recording)", (200, 200, 200)
        cv2.circle(small, (20, 24), 8, color, -1)
        cv2.putText(small, label, (36, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(small, label, (36, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2, cv2.LINE_AA)
        cv2.imshow(self._win, small)
        cv2.waitKey(1)
        try:
            if cv2.getWindowProperty(self._win, cv2.WND_PROP_VISIBLE) < 1:
                # User closed the preview with its X button.
                self._win = None
                self.cfg.preview = False
                self._emit("preview")
        except cv2.error:
            self._win = None

    def _close_preview(self) -> None:
        if self._win is not None:
            try:
                cv2.destroyWindow(self._win)
                cv2.waitKey(1)
            except cv2.error:
                pass
            self._win = None

    # -- main loop --------------------------------------------------------
    def run(self, stop_flag: Callable[[], bool]) -> None:
        self.keys.start()
        self.mouse.start()
        next_t = time.monotonic()
        try:
            while not stop_flag():
                interval = 1.0 / max(1, self.cfg.fps)
                self.tracker.poll()
                self._handle_requests()

                want_preview = self.cfg.preview
                if self.recording or want_preview:
                    try:
                        self._frame(want_preview)
                        if self._frame_err:
                            self.error, self._frame_err = "", False
                    except Exception as exc:  # noqa: BLE001
                        self.error = f"{type(exc).__name__}: {exc}"
                        self._frame_err = True
                        print(f"[recorder] frame error: {self.error}")
                        self._emit("error")
                        time.sleep(0.2)
                else:
                    self._camera = None
                    if self._frame_err:
                        self.error, self._frame_err = "", False
                if not want_preview and self._win is not None:
                    self._close_preview()

                next_t += interval
                sleep = next_t - time.monotonic()
                if sleep > 0:
                    time.sleep(sleep)
                else:
                    next_t = time.monotonic()
        finally:
            self._stop()
            self.keys.stop()
            self.mouse.stop()
            self._close_preview()

    def _frame(self, want_preview: bool) -> None:
        src, origin = self._grab_source()
        if src is None:
            if want_preview:
                blank = np.full((540, 960, 3), 30, np.uint8)
                cv2.putText(blank, self.source_label or "No source", (30, 270),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (220, 220, 220), 2, cv2.LINE_AA)
                self._show_preview(blank)
            return
        self._last_src, self._last_origin = src, origin
        cx, cy = _cursor_pos()

        if self.recording:
            frames = []
            for t in self.tracks:
                if t.name == "reel":
                    frames.append((t, self._render_reel(src, origin, cx, cy)))
                else:
                    frames.append((t, self._render_full(src, origin, cx, cy, (t.width, t.height))))
            if not self.paused:
                for t, f in frames:
                    if not t.write(np.ascontiguousarray(f, dtype=np.uint8)):
                        self.error = f"Encoder stopped unexpectedly [{t.name}]"
                        self._emit("error")
                        self._stop()
                        break
                else:
                    self._rec_frames += 1
            if want_preview and frames:
                self._show_preview(frames[0][1])
        elif want_preview:
            mode = self.cfg.mode
            if mode in ("reel", "both"):
                frame = self._render_reel(src, origin, cx, cy)
            else:
                h, w = src.shape[:2]
                frame = self._render_full(src, origin, cx, cy, (w, h))
            self._show_preview(frame)
