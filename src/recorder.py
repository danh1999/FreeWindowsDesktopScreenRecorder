"""Capture -> compose -> encode engine.

One background loop runs for the life of the app. Each frame it:
  1. works out the source rectangle (a monitor, the last-used program, or a
     chosen window),
  2. grabs it,
  3. renders the active output "tracks":
       - "full": the source at its own size (letter-boxed if a window resizes)
       - "reel": a 9:16 crop that follows the cursor, 1080x1920
  4. writes them to ffmpeg while recording, and/or hands a small copy to the
     app's preview window.

Timing: frames are written against the wall clock, so if capture or encoding
can't keep up the last frame is repeated instead of the video speeding up.
Audio (mic / computer sound) is recorded alongside to WAV and mixed into the
MP4(s) when recording stops.

The GUI / hotkeys never touch the encoders directly: they post requests that
the loop applies between frames, so there are no threading races.
Settings live on the shared Config object and are read every frame, so most
changes (overlays, preview, capture source) apply instantly.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

import plat
from audio import AudioCapture
from camera import Camera
from capture import RegionCapture, get_screen_capture
from config import Config
from overlay import KeystrokeOverlay, MouseOverlay, draw_cursor

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _get_ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


_mouse_ctl = None


def _cursor_pos() -> Tuple[int, int]:
    """Cursor in screen coordinates (pixels on Windows, points on macOS)."""
    global _mouse_ctl
    if sys.platform == "win32":
        try:
            import win32api

            return win32api.GetCursorPos()
        except Exception:  # noqa: BLE001
            pass
    if _mouse_ctl is None:
        from inputhooks import mouse

        _mouse_ctl = mouse.Controller()
    x, y = _mouse_ctl.position
    return int(x), int(y)


def _even(v: int) -> int:
    return max(2, int(v) // 2 * 2)


_HW_ENCODERS = (("h264_videotoolbox",) if sys.platform == "darwin"
                else ("h264_nvenc", "h264_qsv", "h264_amf"))  # NVIDIA, Intel, AMD
_encoder_cache: Optional[str] = None


def _encoder_works(name: str) -> bool:
    """Encode a few tiny frames to see if this GPU encoder really works here."""
    w, h, n = 256, 256, 5
    cmd = [_get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "30",
           "-i", "-", "-c:v", name, "-pix_fmt", "yuv420p", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, input=bytes(w * h * 3 * n), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=15, creationflags=CREATE_NO_WINDOW)
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def pick_encoder(cfg: Config) -> str:
    """GPU encoder if one works (much faster), else x264 on the CPU."""
    global _encoder_cache
    if cfg.encoder == "cpu":
        return "libx264"
    if _encoder_cache is None:
        _encoder_cache = next((e for e in _HW_ENCODERS if _encoder_works(e)), "libx264")
        print(f"[recorder] video encoder: {_encoder_cache}")
    return _encoder_cache


def _encoder_args(cfg: Config) -> List[str]:
    enc = pick_encoder(cfg)
    q = cfg.crf
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p4", "-rc", "vbr", "-cq", str(q + 1), "-b:v", "0"]
    if enc == "h264_qsv":
        return ["-c:v", enc, "-preset", "faster", "-global_quality", str(q + 2)]
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, "-q:v", str(max(30, 90 - q * 2)), "-realtime", "1"]
    if enc == "h264_amf":
        return ["-c:v", enc, "-quality", "speed", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2)]
    return ["-c:v", "libx264", "-preset", cfg.preset, "-crf", str(q)]


class Track:
    """One output file + its ffmpeg encoder, fed from its own writer thread.

    The writer thread means a slow encoder never stalls screen capture; frames
    queue up briefly instead.
    """

    def __init__(self, cfg: Config, name: str, width: int, height: int):
        self.cfg = cfg
        self.name = name
        self.width = width
        self.height = height
        self.proc: Optional[subprocess.Popen] = None
        self.path = ""
        self.frames = 0
        self.failed = False
        self._q: "queue.Queue" = queue.Queue(maxsize=6)
        self._thread: Optional[threading.Thread] = None

    def open(self, path: str) -> None:
        self.path = path
        self.frames = 0
        self.failed = False
        cmd = [
            _get_ffmpeg_exe(), "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{self.width}x{self.height}", "-r", str(self.cfg.fps),
            "-i", "-", "-an",
            *_encoder_args(self.cfg),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            path,
        ]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
        )
        self._thread = threading.Thread(target=self._writer, daemon=True, name=f"writer-{self.name}")
        self._thread.start()

    def _writer(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            data, count = item
            try:
                for _ in range(count):
                    self.proc.stdin.write(data)  # type: ignore[union-attr]
            except (BrokenPipeError, OSError, ValueError, AttributeError):
                self.failed = True

    def write(self, frame: np.ndarray, count: int = 1) -> bool:
        """Queue a frame to be written `count` times (count > 1 fills gaps)."""
        if self.failed or self.proc is None or count < 1:
            return not self.failed
        self._q.put((frame.tobytes(), count))
        self.frames += count
        return True

    def close(self) -> None:
        if self._thread is not None:
            self._q.put(None)
            self._thread.join(timeout=60)
            self._thread = None
        if self.proc is not None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.wait(timeout=60)
            except Exception:  # noqa: BLE001
                self.proc.kill()
            self.proc = None


class Recorder:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.keys = KeystrokeOverlay(cfg)
        self.mouse = MouseOverlay(cfg)
        self.region = RegionCapture()
        self.tracker = plat.ForegroundTracker()

        self.recording = False
        self.paused = False
        self.saving = False
        self.tracks: List[Track] = []
        self.audio: List[AudioCapture] = []
        self.last_files: List[str] = []
        self.error = ""
        self.source_label = ""
        self.capture_fps = 0.0
        self.on_event: Optional[Callable[[str], None]] = None  # GUI callback

        # Latest preview image (small BGR array) for the app to show.
        self.preview_image: Optional[np.ndarray] = None
        self.preview_seq = 0

        self._requests: List[str] = []
        self._req_lock = threading.Lock()
        self._locked_hwnd: Optional[int] = None
        self._window_hwnd: Optional[int] = None
        self._camera: Optional[Camera] = None
        self._last = None  # (img, origin, k)
        self._rec_frames = 0
        self._frame_err = False
        self._rec_start = 0.0
        self._pause_started = 0.0
        self._paused_total = 0.0
        self._last_loop = 0.0
        self._final_paths: Dict[str, str] = {}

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
        """Real recorded time (wall clock, pauses excluded)."""
        if not self.recording:
            return 0.0
        now = self._pause_started if self.paused else time.monotonic()
        return max(0.0, now - self._rec_start - self._paused_total)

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
            if self.recording and plat.is_window(self._locked_hwnd):
                return self._locked_hwnd
            return self.tracker.last
        if src == "window":
            if not plat.is_window(self._window_hwnd):
                self._window_hwnd = plat.find_window(self.cfg.window_title, self.cfg.window_exe)
            return self._window_hwnd
        return None

    def _limit(self, img: np.ndarray, k: float) -> Tuple[np.ndarray, float]:
        """Scale very large captures down so processing keeps up."""
        mw = self.cfg.max_capture_width
        h, w = img.shape[:2]
        if mw and w > mw:
            f = mw / w
            img = cv2.resize(img, (mw, max(2, int(h * f))), interpolation=cv2.INTER_AREA)
            k *= f
        return img, k

    def _grab_source(self):
        """Return (BGR image, (screen_x, screen_y) of its top-left, pixels per screen unit)."""
        if self.cfg.source == "screen":
            cap = get_screen_capture(self.cfg.monitor_index)
            frame = cap.grab()
            k = frame.shape[1] / max(1, cap.width)
            self.source_label = f"Monitor {self.cfg.monitor_index + 1} · {frame.shape[1]}×{frame.shape[0]}"
            img, k = self._limit(frame, k)
            return img, (cap.left, cap.top), k

        hwnd = self._target_hwnd()
        if not hwnd:
            self.source_label = ("Click into the app you want to record"
                                 if self.cfg.source == "active" else "Chosen window not found")
            return None, (0, 0), 1.0
        if plat.is_minimised(hwnd):
            self.source_label = "Window is minimised"
            return self._last if self._last else (None, (0, 0), 1.0)
        rect = plat.window_rect(hwnd, clip=False)
        img = plat.grab_window(hwnd)  # macOS: the window itself
        if img is None:
            rect = plat.window_rect(hwnd)
            img = self.region.grab(rect)
        if img is None:
            return self._last if self._last else (None, (0, 0), 1.0)
        k = img.shape[1] / max(1, rect[2] - rect[0])
        title = plat.window_title(hwnd) or plat.window_exe(hwnd)
        self.source_label = f"{title[:48]} · {img.shape[1]}×{img.shape[0]}"
        img, k = self._limit(img, k)
        return img, (rect[0], rect[1]), k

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
            if fw > 3840:
                fh, fw = int(fh * 3840 / fw), 3840
            tracks.append(Track(self.cfg, "full", _even(fw), _even(fh)))
        return tracks

    def _start(self) -> None:
        if self.recording:
            return
        if self.cfg.source == "active":
            self._locked_hwnd = self.tracker.poll()
        src, _, _ = self._grab_source()
        if src is None:
            self.error = "Nothing to record yet: " + (self.source_label or "no source")
            self._emit("error")
            return
        h, w = src.shape[:2]
        self.tracks = self._build_tracks(w, h)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        multi = len(self.tracks) > 1
        want_audio = self.cfg.record_mic or self.cfg.record_system
        self._final_paths = {}
        try:
            for t in self.tracks:
                final = self._path_for(t, stamp, multi)
                self._final_paths[t.name] = final
                # With audio, video goes to a temp file and is muxed on stop.
                t.open(final[:-4] + ".video-only.mp4" if want_audio else final)
                print(f"[recorder] RECORDING [{t.name}] {t.width}x{t.height} -> {final}")
        except Exception as exc:  # noqa: BLE001
            for t in self.tracks:
                t.close()
            self.tracks = []
            self.error = f"Could not start encoder: {exc}"
            self._emit("error")
            return

        self.error = ""
        self._rec_frames = 0
        self._paused_total = 0.0
        self.capture_fps = 0.0
        self._last_loop = 0.0
        self.paused = False
        self._rec_start = time.monotonic()
        self.recording = True

        self.audio = []
        tmp = os.path.join(self._video_folder(), f".{self.cfg.filename_prefix}_{stamp}")
        for kind, on, dev in (("mic", self.cfg.record_mic, self.cfg.mic_device),
                              ("system", self.cfg.record_system, self.cfg.system_device)):
            if on:
                a = AudioCapture(kind, dev, lambda: self.elapsed, lambda: self.paused)
                a.start(f"{tmp}.{kind}.wav")
                self.audio.append(a)
        self._emit("started")

    def _stop(self) -> None:
        if not self.recording:
            return
        final_seconds = self.elapsed
        self.recording = False
        self.paused = False
        self._locked_hwnd = None
        tracks, audio, finals = self.tracks, self.audio, dict(self._final_paths)
        self.tracks, self.audio = [], []
        self.saving = True
        self._emit("saving")
        threading.Thread(target=self._finish, args=(tracks, audio, finals, final_seconds),
                         daemon=True, name="finish").start()

    def _finish(self, tracks, audio, finals, final_seconds) -> None:
        """Close encoders, stop audio and mix it in (runs off the capture loop)."""
        files, errors = [], []
        for t in tracks:
            t.close()
        wavs = []
        for a in audio:
            p = a.stop(final_seconds)
            if p:
                wavs.append(p)
            if a.error:
                errors.append(a.error)
        for t in tracks:
            if not t.frames:
                continue
            final = finals.get(t.name, t.path)
            if t.path != final:
                if wavs and self._mux(t.path, wavs, final):
                    _remove(t.path)
                else:
                    os.replace(t.path, final)
                    if wavs:
                        errors.append("Couldn't add the audio; saved video only")
            files.append(final)
            print(f"[recorder] saved [{t.name}] {t.frames} frames -> {final}")
        for w in wavs:
            _remove(w)
        for a in audio:
            _remove(a.path)
        self.last_files = files
        if errors:
            self.error = "; ".join(errors)
        self.saving = False
        self._emit("stopped")

    @staticmethod
    def _mux(video: str, wavs: List[str], out: str) -> bool:
        cmd = [_get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", video]
        for w in wavs:
            cmd += ["-i", w]
        if len(wavs) == 1:
            cmd += ["-map", "0:v", "-map", "1:a"]
        else:
            chains = "".join(f"[{i + 1}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}];"
                             for i in range(len(wavs)))
            ins = "".join(f"[a{i}]" for i in range(len(wavs)))
            cmd += ["-filter_complex",
                    f"{chains}{ins}amix=inputs={len(wavs)}:duration=longest,volume={len(wavs)}[aout]",
                    "-map", "0:v", "-map", "[aout]"]
        cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-movflags", "+faststart", out]
        try:
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                 timeout=1800, creationflags=CREATE_NO_WINDOW)
            if res.returncode != 0:
                print(f"[recorder] mux failed: {res.stderr.decode(errors='replace')[-400:]}")
            return res.returncode == 0 and os.path.exists(out)
        except Exception as exc:  # noqa: BLE001
            print(f"[recorder] mux failed: {exc}")
            return False

    def _handle_requests(self) -> None:
        with self._req_lock:
            reqs, self._requests = self._requests, []
        for r in reqs:
            if r == "toggle":
                if self.recording:
                    self._stop()
                elif not self.saving:
                    self._start()
            elif r == "start" and not self.saving:
                self._start()
            elif r == "stop":
                self._stop()
            elif r == "pause" and self.recording:
                self.paused = not self.paused
                if self.paused:
                    self._pause_started = time.monotonic()
                else:
                    self._paused_total += time.monotonic() - self._pause_started
                self._emit("paused" if self.paused else "resumed")

    # -- rendering --------------------------------------------------------
    @staticmethod
    def _ui_scale(w: int, h: int) -> float:
        return max(0.55, min(2.0, min(w, h) / 1080.0))

    def _render_reel(self, src, origin, k, cx, cy) -> np.ndarray:
        h, w = src.shape[:2]
        if self._camera is None:
            self._camera = Camera(self.cfg, w, h)
        self._camera.set_source_size(w, h)
        ox, oy = origin
        x0, y0, x1, y1 = self._camera.update((cx - ox) * k, (cy - oy) * k)
        crop = src[y0:y1, x0:x1]
        ow, oh = self.cfg.out_width, self.cfg.out_height
        out = cv2.resize(crop, (ow, oh), interpolation=cv2.INTER_LINEAR)
        sx = ow / max(1, x1 - x0) * k
        sy = oh / max(1, y1 - y0) * k
        self._draw_overlays(out, ox + x0 / k, oy + y0 / k, sx, sy, cx, cy)
        return out

    def _render_full(self, src, origin, k, cx, cy, size: Tuple[int, int]) -> np.ndarray:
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
        self._draw_overlays(out, ox - dx / (s * k), oy - dy / (s * k), s * k, s * k, cx, cy)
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

    def _publish_preview(self, frame: np.ndarray) -> None:
        h, w = frame.shape[:2]
        ph = self.cfg.preview_height if h >= w else int(self.cfg.preview_height * 0.6)
        pw = max(1, int(ph * w / h))
        self.preview_image = cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA)
        self.preview_seq += 1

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
                    self.preview_image = None
                    if self._frame_err:
                        self.error, self._frame_err = "", False

                next_t += interval
                sleep = next_t - time.monotonic()
                if sleep > 0:
                    time.sleep(sleep)
                else:
                    next_t = time.monotonic()
        finally:
            self._stop()
            for _ in range(600):  # wait (max 60 s) for files to finish saving
                if not self.saving:
                    break
                time.sleep(0.1)
            self.keys.stop()
            self.mouse.stop()

    def _screen_allowed(self) -> bool:
        now = time.monotonic()
        if now - getattr(self, "_perm_checked", 0) > 3:
            self._perm_checked, self._perm_ok = now, plat.screen_permission_ok()
        return getattr(self, "_perm_ok", True)

    def _frame(self, want_preview: bool) -> None:
        src, origin, k = self._grab_source()
        if src is not None and not self._screen_allowed():
            self.source_label = "macOS Screen Recording permission is off: only the desktop is visible"
        if src is None:
            if want_preview:
                blank = np.full((540, 960, 3), 30, np.uint8)
                cv2.putText(blank, self.source_label or "No source", (30, 270),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (220, 220, 220), 2, cv2.LINE_AA)
                self._publish_preview(blank)
            return
        self._last = (src, origin, k)
        now = time.monotonic()
        if self.recording and self._last_loop:
            inst = 1.0 / max(1e-3, now - self._last_loop)
            self.capture_fps = inst if not self.capture_fps else self.capture_fps * 0.9 + inst * 0.1
        self._last_loop = now
        cx, cy = _cursor_pos()

        if self.recording:
            frames = []
            for t in self.tracks:
                if t.name == "reel":
                    frames.append((t, self._render_reel(src, origin, k, cx, cy)))
                else:
                    frames.append((t, self._render_full(src, origin, k, cx, cy, (t.width, t.height))))
            if not self.paused:
                # Keep the video in step with real time: if capture fell
                # behind, repeat this frame to fill the gap (so playback is
                # never sped up); if we're ahead, skip writing this one.
                fps = max(1, self.cfg.fps)
                due = int(self.elapsed * fps) + 1
                count = min(due - self._rec_frames, fps * 5)
                if count > 0:
                    ok = True
                    for t, f in frames:
                        if not t.write(np.ascontiguousarray(f, dtype=np.uint8), count):
                            ok = False
                            self.error = f"Encoder stopped unexpectedly [{t.name}]"
                    if ok:
                        self._rec_frames += count
                    else:
                        self._emit("error")
                        self._stop()
                        return
            if want_preview and frames:
                self._publish_preview(frames[0][1])
        elif want_preview:
            if self.cfg.mode in ("reel", "both"):
                frame = self._render_reel(src, origin, k, cx, cy)
            else:
                h, w = src.shape[:2]
                frame = self._render_full(src, origin, k, cx, cy, (w, h))
            if not self._screen_allowed():
                frame = frame.copy()
                msg = "Allow Screen Recording in System Settings, then reopen"
                cv2.rectangle(frame, (0, 0), (frame.shape[1], 70), (40, 40, 200), -1)
                cv2.putText(frame, msg, (20, 46), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2, cv2.LINE_AA)
            self._publish_preview(frame)


def _remove(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
