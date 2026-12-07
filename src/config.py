"""Central configuration for Reel Recorder.

Every field here is also persisted to settings.json by settings.py, so the
settings panel and the command line both drive the same object.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Tuple


def default_video_dir() -> str:
    home = os.path.expanduser("~")
    return os.path.join(home, "Videos", "Reel Recorder")


@dataclass
class Config:
    # --- What to capture -------------------------------------------------
    # "screen" = a whole monitor, "active" = whichever program you were last
    # using (locked when recording starts), "window" = a specific window.
    source: str = "screen"
    monitor_index: int = 0
    window_title: str = ""         # remembered target for source == "window"
    window_exe: str = ""

    # --- Output format ---------------------------------------------------
    # "full" = normal size only, "reel" = Instagram Reel 9:16 only,
    # "both" = both files at the same time.
    mode: str = "full"
    out_width: int = 1080          # Reel width
    out_height: int = 1920         # Reel height (9:16)
    full_width: int = 0            # 0 = native size of the screen/window
    full_height: int = 0
    fps: int = 30
    output_path: str = ""          # CLI only: explicit file path
    video_dir: str = ""            # "" = Videos\Reel Recorder
    filename_prefix: str = "Screencapture"
    crf: int = 18                  # x264 quality (lower = better/bigger)
    preset: str = "veryfast"

    # --- Reel camera -----------------------------------------------------
    # Camera stays still while the cursor is inside this middle share of the
    # frame; once it leaves, the camera glides to re-centre the cursor.
    reel_center_zone: float = 0.30
    # Spring speed in Hz: higher = snappier, lower = floatier.
    reel_follow_speed: float = 1.1

    # --- Overlays --------------------------------------------------------
    draw_cursor: bool = True
    cursor_scale: float = 1.8
    show_clicks: bool = True       # "mouse" overlay covers clicks + scrolls
    show_scrolls: bool = True
    click_duration_ms: int = 450
    click_max_radius: int = 90
    scroll_duration_ms: int = 500
    scroll_radius: int = 80

    show_keystrokes: bool = True
    modifiers_only: bool = False
    overlay_duration_ms: int = 1600
    overlay_fade_ms: int = 350
    overlay_corner: str = "bottom-left"
    overlay_margin: int = 60
    overlay_font_scale: float = 1.4
    overlay_max_items: int = 3

    # --- Preview ---------------------------------------------------------
    preview: bool = True
    preview_height: int = 780

    # --- App behaviour ---------------------------------------------------
    hide_panel_from_capture: bool = True
    minimise_on_record: bool = False
    check_updates: bool = True

    # --- Hotkeys ---------------------------------------------------------
    hotkeys_enabled: bool = True
    start_stop_key: str = "f9"
    preview_toggle_key: str = "f10"
    pause_key: str = "f11"
    quit_key: str = ""             # GUI app quits from its window

    def resolved_video_dir(self) -> str:
        return self.video_dir or default_video_dir()

    def crop_size(self, src_w: int, src_h: int) -> Tuple[int, int]:
        """Largest out_width:out_height (9:16) rect that fits inside the source."""
        aspect = self.out_width / self.out_height
        crop_h = src_h
        crop_w = int(round(crop_h * aspect))
        if crop_w > src_w:
            crop_w = src_w
            crop_h = int(round(crop_w / aspect))
        return max(2, crop_w), max(2, crop_h)
