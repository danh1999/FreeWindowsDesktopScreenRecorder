"""Overlays drawn onto the output frame: cursor, clicks/scrolls and keystrokes.

dxcam does not capture the OS cursor, so we draw our own arrow. A pynput
listener records the most recent key combos and they are rendered as fading
chips in a bottom corner.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import List, Optional

import cv2
import numpy as np
from pynput import keyboard, mouse

from config import Config


# --- Synthetic cursor -------------------------------------------------------

# Classic pointer arrow as a polygon (in a ~ 16x22 unit box).
_ARROW = np.array(
    [
        (0, 0),
        (0, 16),
        (4, 12),
        (7, 19),
        (10, 18),
        (7, 11),
        (12, 11),
    ],
    dtype=np.float32,
)


def draw_cursor(frame: np.ndarray, x: float, y: float, scale: float = 1.8) -> None:
    """Draw a pointer arrow with its tip at (x, y), with a soft shadow."""
    base = (_ARROW * scale).astype(np.int32)
    base[:, 0] += int(x)
    base[:, 1] += int(y)
    shadow = base.copy()
    shadow[:, 0] += max(2, int(scale))
    shadow[:, 1] += max(2, int(scale))
    cv2.fillPoly(frame, [shadow], (0, 0, 0))
    cv2.fillPoly(frame, [base], (255, 255, 255))
    cv2.polylines(frame, [base], isClosed=True, color=(0, 0, 0), thickness=max(1, int(scale)))


# --- Keystroke overlay ------------------------------------------------------

_MODIFIER_KEYS = {
    keyboard.Key.ctrl,
    keyboard.Key.ctrl_l,
    keyboard.Key.ctrl_r,
    keyboard.Key.alt,
    keyboard.Key.alt_l,
    keyboard.Key.alt_r,
    keyboard.Key.alt_gr,
    keyboard.Key.shift,
    keyboard.Key.shift_l,
    keyboard.Key.shift_r,
    keyboard.Key.cmd,
    keyboard.Key.cmd_l,
    keyboard.Key.cmd_r,
}

_MOD_LABEL = {
    "ctrl": "Ctrl",
    "ctrl_l": "Ctrl",
    "ctrl_r": "Ctrl",
    "alt": "Alt",
    "alt_l": "Alt",
    "alt_r": "Alt",
    "alt_gr": "Alt",
    "shift": "Shift",
    "shift_l": "Shift",
    "shift_r": "Shift",
    "cmd": "Win",
    "cmd_l": "Win",
    "cmd_r": "Win",
}

_KEY_LABEL = {
    "space": "Space",
    "enter": "Enter",
    "return": "Enter",
    "backspace": "Backspace",
    "delete": "Del",
    "tab": "Tab",
    "esc": "Esc",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "page_up": "PgUp",
    "page_down": "PgDn",
    "home": "Home",
    "end": "End",
}


@dataclass
class _Chip:
    text: str
    born: float


class KeystrokeOverlay:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._chips: List[_Chip] = []
        self._active_mods: List[str] = []  # ordered, deduped modifier labels
        self._listener: Optional[keyboard.Listener] = None
        # Control keys should not appear in the on-screen shortcut list.
        self._ignore = {
            cfg.start_stop_key.lower(),
            cfg.quit_key.lower(),
            cfg.preview_toggle_key.lower(),
            cfg.pause_key.lower(),
        }

    # -- listener ---------------------------------------------------------
    def start(self) -> None:
        # Always listen; the setting is checked live so it can be toggled.
        self._listener = keyboard.Listener(
            on_press=self._on_press, on_release=self._on_release
        )
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def _mod_label(self, key) -> Optional[str]:
        name = getattr(key, "name", None)
        if name in _MOD_LABEL:
            return _MOD_LABEL[name]
        return None

    def _key_label(self, key) -> Optional[str]:
        # Character keys
        char = getattr(key, "char", None)
        if char is not None and char != "":
            # Ctrl+letter arrives as a control char (\x01..\x1a); normalize it.
            if len(char) == 1 and ord(char) < 32:
                return chr(ord(char) + 96).upper()
            if char.isprintable():
                return char.upper() if len(char) == 1 else char
        # vk fallback: Alt+letter (and some layouts) deliver char=None.
        vk = getattr(key, "vk", None)
        if vk is not None:
            if 65 <= vk <= 90 or 48 <= vk <= 57:   # A-Z, 0-9
                return chr(vk)
            if 96 <= vk <= 105:                     # numpad 0-9
                return chr(vk - 48)
        name = getattr(key, "name", None)
        if name is None:
            return None
        if name in _KEY_LABEL:
            return _KEY_LABEL[name]
        if name.startswith("f") and name[1:].isdigit():
            return name.upper()
        return name.replace("_", " ").title()

    def _on_press(self, key) -> None:
        if key in _MODIFIER_KEYS:
            label = self._mod_label(key)
            with self._lock:
                if label and label not in self._active_mods:
                    self._active_mods.append(label)
            return

        if not self.cfg.show_keystrokes:
            return
        name = getattr(key, "name", None)
        if name is not None and name.lower() in self._ignore:
            return

        label = self._key_label(key)
        if label is None:
            return
        with self._lock:
            mods = list(self._active_mods)
        if self.cfg.modifiers_only and not mods:
            return
        combo = " + ".join(mods + [label])
        with self._lock:
            self._chips.append(_Chip(combo, time.monotonic()))
            # trim history
            if len(self._chips) > self.cfg.overlay_max_items * 2:
                self._chips = self._chips[-self.cfg.overlay_max_items * 2 :]

    def _on_release(self, key) -> None:
        if key in _MODIFIER_KEYS:
            label = self._mod_label(key)
            with self._lock:
                if label in self._active_mods:
                    self._active_mods.remove(label)

    # -- rendering --------------------------------------------------------
    def draw(self, frame: np.ndarray, ui: float = 1.0) -> None:
        if not self.cfg.show_keystrokes:
            return
        now = time.monotonic()
        life = self.cfg.overlay_duration_ms / 1000.0
        fade = max(self.cfg.overlay_fade_ms / 1000.0, 1e-3)

        with self._lock:
            chips = [c for c in self._chips if (now - c.born) < life]
            self._chips = chips[-self.cfg.overlay_max_items * 2 :]
            visible = chips[-self.cfg.overlay_max_items :]

        if not visible:
            return

        h, w = frame.shape[:2]
        margin = int(self.cfg.overlay_margin * ui)
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = self.cfg.overlay_font_scale * ui
        thickness = max(2, int(round(scale * 2)))
        pad_x, pad_y = int(28 * scale / 1.4), int(18 * scale / 1.4)
        gap = int(18 * scale / 1.4)

        # Stack newest at the bottom.
        y_cursor = h - margin
        for chip in reversed(visible):
            age = now - chip.born
            alpha = 1.0
            if age > life - fade:
                alpha = max(0.0, (life - age) / fade)

            (tw, th), base = cv2.getTextSize(chip.text, font, scale, thickness)
            box_w = tw + pad_x * 2
            box_h = th + base + pad_y * 2

            if self.cfg.overlay_corner == "bottom-right":
                x1 = w - margin
                x0 = x1 - box_w
            else:  # bottom-left
                x0 = margin
                x1 = x0 + box_w
            y1 = y_cursor
            y0 = y1 - box_h

            self._blend_chip(frame, chip.text, x0, y0, x1, y1, alpha, font, scale, thickness, pad_x, pad_y, th, base)
            y_cursor = y0 - gap

    @staticmethod
    def _blend_chip(frame, text, x0, y0, x1, y1, alpha, font, scale, thickness, pad_x, pad_y, th, base):
        x0 = max(0, x0)
        y0 = max(0, y0)
        x1 = min(frame.shape[1], x1)
        y1 = min(frame.shape[0], y1)
        if x1 <= x0 or y1 <= y0:
            return
        roi = frame[y0:y1, x0:x1]
        layer = roi.copy()
        # Rounded-ish background: filled rect (kept simple and fast).
        cv2.rectangle(layer, (0, 0), (x1 - x0 - 1, y1 - y0 - 1), (28, 28, 28), -1)
        cv2.rectangle(layer, (0, 0), (x1 - x0 - 1, y1 - y0 - 1), (90, 90, 90), 2)
        text_org = (pad_x, pad_y + th)
        cv2.putText(layer, text, text_org, font, scale, (255, 255, 255), thickness, cv2.LINE_AA)
        cv2.addWeighted(layer, alpha, roi, 1 - alpha, 0, roi)


# --- Mouse click / scroll overlay ------------------------------------------

# BGR accent colors per button.
_CLICK_COLORS = {
    "left": (80, 200, 255),    # amber
    "right": (255, 170, 60),   # blue
    "middle": (120, 230, 120), # green
}


@dataclass
class _Click:
    x: float
    y: float
    born: float
    color: tuple


@dataclass
class _Scroll:
    x: float
    y: float
    born: float
    dy: int


class MouseOverlay:
    """Listens for clicks/scrolls and draws ripples + a scroll highlight.

    Positions are captured in screen pixels and mapped into output space at draw
    time using the current crop rect and scale.
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._clicks: List[_Click] = []
        self._scrolls: List[_Scroll] = []
        self._listener: Optional[mouse.Listener] = None

    def start(self) -> None:
        self._listener = mouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def _on_click(self, x, y, button, pressed) -> None:
        if not pressed or not self.cfg.show_clicks:
            return
        name = getattr(button, "name", "left")
        color = _CLICK_COLORS.get(name, _CLICK_COLORS["left"])
        with self._lock:
            self._clicks.append(_Click(float(x), float(y), time.monotonic(), color))
            self._clicks = self._clicks[-12:]

    def _on_scroll(self, x, y, dx, dy) -> None:
        if not self.cfg.show_scrolls:
            return
        with self._lock:
            self._scrolls.append(_Scroll(float(x), float(y), time.monotonic(), int(dy)))
            self._scrolls = self._scrolls[-12:]

    def draw(self, frame: np.ndarray, x0: float, y0: float, sx: float, sy: float,
             ui: float = 1.0) -> None:
        now = time.monotonic()
        h, w = frame.shape[:2]

        def to_out(px, py):
            return (px - x0) * sx, (py - y0) * sy

        # --- scroll highlight (drawn under clicks) ---
        if self.cfg.show_scrolls:
            life = self.cfg.scroll_duration_ms / 1000.0
            with self._lock:
                scrolls = [s for s in self._scrolls if (now - s.born) < life]
                self._scrolls = scrolls
            for s in scrolls:
                t = (now - s.born) / life
                alpha = max(0.0, 1.0 - t) * 0.5
                ox, oy = to_out(s.x, s.y)
                if not (0 <= ox < w and 0 <= oy < h):
                    continue
                r = max(10, int(self.cfg.scroll_radius * ui))
                x1, y1 = int(ox - r), int(oy - r)
                x2, y2 = int(ox + r), int(oy + r)
                x1c, y1c = max(0, x1), max(0, y1)
                x2c, y2c = min(w, x2), min(h, y2)
                if x2c <= x1c or y2c <= y1c:
                    continue
                roi = frame[y1c:y2c, x1c:x2c]
                layer = roi.copy()
                cv2.circle(layer, (int(ox) - x1c, int(oy) - y1c), r, (60, 220, 255), -1)
                cv2.addWeighted(layer, alpha, roi, 1 - alpha, 0, roi)
                # direction chevrons
                arrow = "^" if s.dy > 0 else "v"
                cv2.putText(frame, arrow, (int(ox) - 12, int(oy) + 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 3, cv2.LINE_AA)

        # --- click ripples ---
        if self.cfg.show_clicks:
            life = self.cfg.click_duration_ms / 1000.0
            r_max = max(20, int(self.cfg.click_max_radius * ui))
            with self._lock:
                clicks = [c for c in self._clicks if (now - c.born) < life]
                self._clicks = clicks
            for c in clicks:
                t = (now - c.born) / life
                radius = int(12 * ui + (r_max - 12 * ui) * t)
                alpha = max(0.0, 1.0 - t)
                ox, oy = to_out(c.x, c.y)
                if not (0 <= ox < w and 0 <= oy < h):
                    continue
                overlay = frame.copy()
                cv2.circle(overlay, (int(ox), int(oy)), radius, c.color, 4, cv2.LINE_AA)
                cv2.circle(overlay, (int(ox), int(oy)), max(3, int(radius * 0.15)), c.color, -1, cv2.LINE_AA)
                cv2.addWeighted(overlay, alpha, frame, 1 - alpha, 0, frame)
