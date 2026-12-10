"""Reel Recorder - headless command-line mode (no settings panel).

    python src/main.py --mode both --source active

Uses your saved panel settings as defaults; flags override them for this run.
F9 start/stop, F11 pause, F10 preview, F12 quit.
"""

from __future__ import annotations

import argparse
import threading

import plat

plat.set_dpi_aware()

from inputhooks import keyboard  # noqa: E402

import settings  # noqa: E402
from capture import release_all  # noqa: E402
from recorder import Recorder  # noqa: E402


def parse_args():
    cfg = settings.load()
    p = argparse.ArgumentParser(description="Reel Recorder (command line)")
    p.add_argument("--mode", choices=["reel", "full", "both"], default=cfg.mode)
    p.add_argument("--source", choices=["screen", "active", "window"], default=cfg.source)
    p.add_argument("--window", default="", help="window title to record (implies --source window)")
    p.add_argument("-o", "--output", default="", help="explicit output .mp4 path")
    p.add_argument("--video-dir", default=cfg.video_dir)
    p.add_argument("--fps", type=int, default=cfg.fps)
    p.add_argument("--monitor", type=int, default=cfg.monitor_index)
    p.add_argument("--center-zone", type=float, default=cfg.reel_center_zone,
                   help="reel camera still zone, share of frame width (0.30 = middle 30%%)")
    p.add_argument("--follow-speed", type=float, default=cfg.reel_follow_speed,
                   help="reel camera spring speed in Hz (0.4 calm - 3.0 snappy)")
    p.add_argument("--no-cursor", action="store_true")
    p.add_argument("--no-keys", action="store_true")
    p.add_argument("--no-mouse", action="store_true", help="no click/scroll effects")
    p.add_argument("--no-preview", action="store_true")
    p.add_argument("--modifiers-only", action="store_true", default=cfg.modifiers_only)
    p.add_argument("--corner", choices=["bottom-left", "bottom-right"], default=cfg.overlay_corner)
    a = p.parse_args()

    cfg.mode, cfg.source = a.mode, a.source
    if a.window:
        cfg.source, cfg.window_title, cfg.window_exe = "window", a.window, ""
    cfg.output_path, cfg.video_dir = a.output, a.video_dir
    cfg.fps, cfg.monitor_index = a.fps, a.monitor
    cfg.reel_center_zone, cfg.reel_follow_speed = a.center_zone, a.follow_speed
    cfg.draw_cursor = cfg.draw_cursor and not a.no_cursor
    cfg.show_keystrokes = cfg.show_keystrokes and not a.no_keys
    if a.no_mouse:
        cfg.show_clicks = cfg.show_scrolls = False
    cfg.preview = False  # the preview window lives in the panel app
    _ = a.no_preview
    cfg.modifiers_only, cfg.overlay_corner = a.modifiers_only, a.corner
    cfg.quit_key = "f12"
    return cfg


def main() -> None:
    cfg = parse_args()
    rec = Recorder(cfg)
    stop = threading.Event()
    rec.on_event = lambda ev: print(f"[{ev}]" + (f" {rec.error}" if ev == "error" else "")
                                    + (f" {rec.last_files}" if ev == "stopped" else ""))
    print(f"Reel Recorder CLI  mode={cfg.mode} source={cfg.source} -> {cfg.resolved_video_dir()}")
    print("F9 start/stop   F11 pause   F10 preview   F12 quit")

    def on_press(key):
        name = getattr(key, "name", None)
        if name == cfg.start_stop_key:
            rec.toggle()
        elif name == cfg.pause_key:
            rec.toggle_pause()
        elif name == cfg.preview_toggle_key:
            rec.toggle_preview()
        elif name == cfg.quit_key:
            stop.set()
            return False

    hk = keyboard.Listener(on_press=on_press)
    hk.daemon = True
    hk.start()
    try:
        rec.run(stop_flag=stop.is_set)
    except KeyboardInterrupt:
        pass
    finally:
        hk.stop()
        release_all()


if __name__ == "__main__":
    main()
