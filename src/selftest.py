"""Self-test for the built app:  ReelRecorder.exe --selftest   (or the .app binary)

Run by the release workflow on Windows Server 2022 (Windows 10 21H2 core),
Windows Server 2025 (Windows 11 24H2 core) and macOS before anything is
published. It checks that every bundled part loads and that ffmpeg can really
encode video and mix audio. Results go to selftest.txt next to the settings
(and stdout); the exit code is 0 when all required checks pass.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
import time
import traceback
import wave


def run() -> int:
    lines, failed = [], []

    def check(name, fn, required=True):
        t = time.monotonic()
        try:
            info = fn() or ""
            lines.append(f"PASS  {name} ({time.monotonic() - t:.1f}s) {info}")
        except Exception as exc:  # noqa: BLE001
            tag = "FAIL" if required else "WARN"
            lines.append(f"{tag}  {name}: {exc}")
            if required:
                failed.append(name)
                lines.append(traceback.format_exc())

    lines.append(f"Reel Recorder self-test on {platform.platform()} / Python {platform.python_version()}")

    def imports():
        import cv2, numpy, mss, PIL, customtkinter  # noqa: F401,E401
        import config, settings, camera, capture, overlay, recorder, plat, audio, updater  # noqa: F401,E401
        return f"opencv {cv2.__version__}, numpy {numpy.__version__}, ctk {customtkinter.__version__}"

    check("core modules", imports)
    def hooks():
        import inputhooks

        return "Quartz event tap" if inputhooks.IS_MAC else "pynput"

    check("keyboard/mouse hooks", hooks)

    def listeners():
        # Actually start the keyboard + mouse listeners for a moment: the step
        # that crashed v1.1.3 on macOS. A crash here kills the self-test.
        from config import Config
        from overlay import KeystrokeOverlay, MouseOverlay

        cfg = Config()
        k, m = KeystrokeOverlay(cfg), MouseOverlay(cfg)
        k.start()
        m.start()
        time.sleep(2.0)
        k.stop()
        m.stop()
        return "started and stopped"

    check("start keyboard/mouse listeners", listeners)

    def ff():
        import recorder

        exe = recorder._get_ffmpeg_exe()
        if not os.path.exists(exe):
            raise RuntimeError(f"ffmpeg missing at {exe}")
        out = subprocess.run([exe, "-version"], capture_output=True, text=True,
                             creationflags=recorder.CREATE_NO_WINDOW).stdout.splitlines()[0]
        return out[:60]

    check("bundled ffmpeg", ff)

    def encode_and_mux():
        import numpy as np
        import recorder
        from config import Config

        cfg = Config()
        cfg.encoder = "cpu"
        d = tempfile.mkdtemp(prefix="rr_selftest_")
        t = recorder.Track(cfg, "full", 320, 240)
        t.open(os.path.join(d, "v.mp4"))
        for i in range(30):
            t.write(np.full((240, 320, 3), i * 8 % 255, np.uint8))
        t.close()
        wav = os.path.join(d, "a.wav")
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes((np.sin(np.arange(48000) / 8) * 8000).astype("<i2").tobytes())
        out = os.path.join(d, "out.mp4")
        if not recorder.Recorder._mux(os.path.join(d, "v.mp4"), [wav, wav], out):
            raise RuntimeError("audio mix failed")
        return f"{os.path.getsize(out)} bytes"

    check("encode video + mix audio", encode_and_mux)

    def gpu():
        import recorder
        from config import Config

        return recorder.pick_encoder(Config())

    check("video encoder pick", gpu, required=False)

    def grab():
        from capture import ScreenCapture

        cap = ScreenCapture(0)
        f = cap.grab()
        return f"{cap.backend} {f.shape[1]}x{f.shape[0]}"

    check("screen capture", grab, required=False)  # CI machines may have no real display

    def windows():
        import plat

        return f"{len(plat.list_windows())} windows listed"

    check("window list", windows, required=False)

    def sound():
        import audio

        return f"{len(audio.list_microphones())} inputs"

    check("audio devices", sound, required=False)

    def tk_ui():
        import customtkinter as ctk

        root = ctk.CTk()
        ctk.CTkButton(root, text="ok").pack()
        ctk.CTkSwitch(root).pack()
        root.update()
        root.destroy()

    check("user interface toolkit", tk_ui, required=sys.platform == "win32")

    lines.append("RESULT: " + ("OK" if not failed else "FAILED: " + ", ".join(failed)))
    text = "\n".join(lines)
    print(text)
    try:
        import settings

        with open(os.path.join(settings.app_data_dir(), "selftest.txt"), "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:  # noqa: BLE001
        pass
    return 0 if not failed else 1
