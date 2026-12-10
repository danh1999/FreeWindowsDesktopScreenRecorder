"""Reel Recorder - settings panel, mini recording bar and preview window.

Run from source:  python src/app.py
Installed:        Start menu / Applications -> Reel Recorder
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser

import plat

plat.set_dpi_aware()  # must happen before Tk / capture start

import customtkinter as ctk  # noqa: E402
from tkinter import filedialog, messagebox  # noqa: E402

import audio  # noqa: E402
import settings  # noqa: E402
import updater  # noqa: E402
from capture import list_monitors, release_all  # noqa: E402
from recorder import Recorder  # noqa: E402
from version import __version__  # noqa: E402

APP_NAME = "Reel Recorder"
IS_MAC = sys.platform == "darwin"

# --- look (matches the approved design) -------------------------------------
BG = "#14161b"
CARD = "#1b1e25"
INSET = "#15171c"
BORDER = "#262a33"
SEG = "#2b3140"
HOVER = "#23272f"
TEXT = "#eef0f4"
MUTED = "#9aa1ad"
LABEL = "#8d94a1"
ACCENT = "#7aa2ff"
ACCENT_BG = "#1d2436"
RED = "#ff4757"
RED_HOVER = "#e63e4d"
GREEN = "#3ddc97"
FAMILY = "SF Pro Text" if IS_MAC else "Segoe UI"
# Mac keyboards send F-keys as media keys unless fn is held.
HOTKEY_HINT = "fn+F9 record · fn+F11 pause" if IS_MAC else "F9 record · F11 pause · F10 preview"


def F(size: int, weight: str = "normal"):
    return ctk.CTkFont(family=FAMILY, size=size, weight=weight)


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return os.path.join(base, rel)


def _setup_logging() -> None:
    # A windowed app has no console; keep a log for troubleshooting.
    if sys.stdout is None or sys.stderr is None or updater.is_frozen():
        try:
            log = open(os.path.join(settings.app_data_dir(), "log.txt"), "a", buffering=1, encoding="utf-8")
            sys.stdout = sys.stderr = log
        except OSError:
            pass


def _hwnd_of(win) -> int:
    try:
        return int(win.wm_frame(), 16)
    except Exception:  # noqa: BLE001
        return 0


def _open_path(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# --- small building blocks ---------------------------------------------------
def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=12, **kw)


def section(parent, title: str):
    box = ctk.CTkFrame(parent, fg_color="transparent")
    box.pack(fill="x", padx=16, pady=(14, 0))
    ctk.CTkLabel(box, text=title.upper(), font=F(11, "bold"), text_color=LABEL, anchor="w").pack(fill="x", pady=(0, 8))
    return box


def option_menu(parent, values, command=None, width=200):
    return ctk.CTkOptionMenu(
        parent, values=values or [""], command=command, width=width, height=40, corner_radius=10,
        fg_color=CARD, button_color=CARD, button_hover_color=HOVER, text_color=TEXT,
        dropdown_fg_color=CARD, dropdown_hover_color=SEG, dropdown_text_color=TEXT,
        font=F(13), dropdown_font=F(13), dynamic_resizing=False)


def segmented(parent, values, command, height=40):
    return ctk.CTkSegmentedButton(
        parent, values=values, command=command, height=height, corner_radius=10, border_width=4,
        fg_color=CARD, selected_color=SEG, selected_hover_color=SEG, unselected_color=CARD,
        unselected_hover_color=HOVER, text_color=TEXT, font=F(13, "bold"))


def switch(parent, command, variable):
    return ctk.CTkSwitch(parent, text="", command=command, variable=variable, width=44,
                         switch_width=40, switch_height=22, progress_color=ACCENT,
                         fg_color="#3a404c", button_color="#ffffff", button_hover_color="#ffffff")


class FormatCard(ctk.CTkFrame):
    """One of the Normal / Reel / Both choice cards."""

    def __init__(self, parent, glyph: str, title: str, sub: str, on_click):
        super().__init__(parent, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=12,
                         cursor="hand2")
        self.icon = ctk.CTkLabel(self, text=glyph, font=ctk.CTkFont(size=22), text_color=MUTED, anchor="w")
        self.icon.pack(fill="x", padx=12, pady=(10, 2))
        self.title = ctk.CTkLabel(self, text=title, font=F(13, "bold"), text_color=TEXT, anchor="w")
        self.title.pack(fill="x", padx=12)
        self.sub = ctk.CTkLabel(self, text=sub, font=F(11), text_color=MUTED, anchor="w")
        self.sub.pack(fill="x", padx=12, pady=(0, 10))
        for w in (self, self.icon, self.title, self.sub):
            w.bind("<Button-1>", lambda e: on_click())

    def set_selected(self, on: bool) -> None:
        self.configure(border_color=ACCENT if on else BORDER, border_width=2 if on else 1,
                       fg_color=ACCENT_BG if on else CARD)
        for w in (self.icon, self.title, self.sub):
            w.configure(fg_color=ACCENT_BG if on else CARD)
        self.icon.configure(text_color=ACCENT if on else MUTED)
        self.sub.configure(text_color="#a9b8db" if on else MUTED)


class ToggleRow(ctk.CTkFrame):
    def __init__(self, parent, glyph: str, label: str, variable, command, first=False, sub: str = ""):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        if not first:
            ctk.CTkFrame(self, height=1, fg_color=BORDER, corner_radius=0).pack(fill="x")
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=8)
        ctk.CTkLabel(row, text=glyph, width=30, height=30, corner_radius=8, fg_color="#242833",
                     text_color="#c8cdd6", font=F(11, "bold")).pack(side="left")
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=12)
        ctk.CTkLabel(txt, text=label, font=F(13), text_color=TEXT, anchor="w").pack(fill="x")
        self.sub = None
        if sub:
            self.sub = ctk.CTkLabel(txt, text=sub, font=F(11), text_color=MUTED, anchor="w", justify="left")
            self.sub.pack(fill="x")
        self.switch = switch(row, command, variable)
        self.switch.pack(side="right")
        self.extra = ctk.CTkFrame(self, fg_color="transparent")  # optional controls under the row


# --- the app -----------------------------------------------------------------
class App:
    def __init__(self) -> None:
        self.cfg = settings.load()
        self.events: "queue.Queue[str]" = queue.Queue()
        self.recorder = Recorder(self.cfg)
        self.recorder.on_event = self.events.put
        self.stop_event = threading.Event()
        self._windows: list = []
        self._hotkeys = None
        self.mini = None
        self.preview_win = None
        self._preview_seq = -1
        self._update_rel = None
        self._mics: list = []

        ctk.set_appearance_mode("dark")
        self.root = ctk.CTk(fg_color=BG)
        self.root.title(APP_NAME)
        try:
            if sys.platform == "win32":
                self.root.iconbitmap(resource_path(os.path.join("assets", "icon.ico")))
            else:
                self._icon_img = tk.PhotoImage(file=resource_path(os.path.join("assets", "icon.png")))
                self.root.iconphoto(True, self._icon_img)
        except Exception:  # noqa: BLE001
            pass
        scale = ctk.ScalingTracker.get_window_scaling(self.root) or 1.0
        h = int(self.root.winfo_screenheight() / scale) - 110
        self._start_size = f"480x{max(560, min(h, 980))}"
        self.root.geometry(self._start_size)
        self.root.minsize(440, 520)
        self.root.resizable(True, True)

        self._build()
        self._load_into_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        # macOS can ignore a size set before the window is first shown: set it again.
        self.root.after(150, lambda: self.root.geometry(self._start_size))

        self.engine = threading.Thread(target=self.recorder.run, args=(self.stop_event.is_set,),
                                       daemon=True, name="engine")
        self.engine.start()
        self._start_hotkeys()
        threading.Thread(target=self._load_audio_devices, daemon=True).start()
        self.root.after(400, self._apply_capture_exclusion)
        self.root.after(200, self._tick)
        self.root.after(66, self._preview_tick)
        if self.cfg.check_updates:
            self.root.after(2500, lambda: self.check_updates(silent=True))
        if IS_MAC:
            self.root.after(1200, self._mac_permissions)

    # ================================================================ build
    def _build(self) -> None:
        r = self.root
        self.v = {
            "keys": tk.BooleanVar(), "mods": tk.BooleanVar(), "mouse": tk.BooleanVar(),
            "cursor": tk.BooleanVar(), "preview": tk.BooleanVar(), "mic": tk.BooleanVar(),
            "system": tk.BooleanVar(), "hide": tk.BooleanVar(), "mini": tk.BooleanVar(),
            "hotkeys": tk.BooleanVar(), "updates": tk.BooleanVar(),
        }

        # ---- hero (always visible) ----
        hero = ctk.CTkFrame(r, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=16)
        hero.pack(fill="x", padx=16, pady=(16, 4))
        top = ctk.CTkFrame(hero, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(16, 10))
        # Text inside a CTkButton widens it, so the dot is a label laid on top.
        self.rec_btn = ctk.CTkButton(top, text="", width=68, height=68, corner_radius=34, fg_color=RED,
                                     hover_color=RED_HOVER, border_width=4, border_color="#3a1f25",
                                     command=self.recorder.toggle)
        self.rec_btn.pack(side="left")
        self.rec_dot = ctk.CTkLabel(self.rec_btn, text="●", width=24, height=24, fg_color=RED,
                                    text_color="#ffffff", font=ctk.CTkFont(size=22), cursor="hand2")
        self.rec_dot.place(relx=0.5, rely=0.5, anchor="center")
        self.rec_dot.bind("<Button-1>", lambda e: self.recorder.toggle())
        mid = ctk.CTkFrame(top, fg_color="transparent")
        mid.pack(side="left", fill="x", expand=True, padx=16)
        self.timer = ctk.CTkLabel(mid, text="00:00", font=F(32, "bold"), text_color=TEXT, anchor="w")
        self.timer.pack(fill="x")
        self.status = ctk.CTkLabel(mid, text="Ready. Press Record or F9", font=F(13), text_color=MUTED,
                                   anchor="w", wraplength=230, justify="left")
        self.status.pack(fill="x")
        self.pause_btn = ctk.CTkButton(top, text="❚❚", width=44, height=44, corner_radius=12,
                                       fg_color="#20242c", hover_color=HOVER, border_width=1,
                                       border_color="#2c313b", text_color="#6d7480", font=F(13, "bold"),
                                       state="disabled", command=self.recorder.toggle_pause)
        self.pause_btn.pack(side="right")
        self.info = ctk.CTkLabel(hero, text="", font=F(12), text_color=MUTED, fg_color=INSET,
                                 corner_radius=10, anchor="w", height=34)
        self.info.pack(fill="x", padx=16, pady=(0, 16), ipadx=10)

        # ---- footer (always visible) ----
        foot = ctk.CTkFrame(r, fg_color=BG, height=48, corner_radius=0)
        foot.pack(side="bottom", fill="x")
        ctk.CTkFrame(r, height=1, fg_color="#1f232b", corner_radius=0).pack(side="bottom", fill="x")
        self.update_lbl = ctk.CTkLabel(foot, text="●  Up to date", font=F(12), text_color=MUTED, cursor="hand2")
        self.update_lbl.pack(side="left", padx=16, pady=8)
        self.update_lbl.bind("<Button-1>", lambda e: self._footer_update_click())
        self.gear = ctk.CTkButton(foot, text="⚙", width=34, height=34, corner_radius=8, fg_color="transparent",
                                  hover_color=HOVER, text_color="#c8cdd6", font=ctk.CTkFont(size=16),
                                  command=self._toggle_app_section)
        self.gear.pack(side="right", padx=10)
        self.keys_hint = ctk.CTkLabel(foot, text=HOTKEY_HINT, font=F(12),
                                      text_color=MUTED)
        self.keys_hint.pack(side="right")

        # ---- scrolling settings ----
        # width: CTkScrollableFrame asks for only 200 px by default, which on
        # macOS became the window's width.
        sc = ctk.CTkScrollableFrame(r, width=440, fg_color=BG, scrollbar_button_color=BORDER,
                                    scrollbar_button_hover_color=SEG, corner_radius=0)
        sc.pack(fill="both", expand=True, pady=(0, 6))
        self.scroll = sc
        self.lockable = []  # widgets disabled while recording

        # What to record
        s = section(sc, "What to record")
        self.src_seg = segmented(s, ["Full screen", "Active app", "Pick window"], self._source_picked)
        self.src_seg.pack(fill="x")
        self.lockable.append(self.src_seg)
        self.src_detail = ctk.CTkFrame(s, fg_color="transparent")
        self.src_detail.pack(fill="x", pady=(8, 0))
        self.mon_menu = option_menu(self.src_detail, [], self._monitor_picked)
        self.win_row = ctk.CTkFrame(self.src_detail, fg_color="transparent")
        self.win_menu = option_menu(self.win_row, ["Choose a window…"], self._window_picked)
        self.win_menu.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(self.win_row, text="↻", width=40, height=40, corner_radius=10, fg_color="#242833",
                      hover_color=SEG, border_width=1, border_color="#2c313b", font=ctk.CTkFont(size=16),
                      command=self._refresh_windows).pack(side="left", padx=(8, 0))
        self.active_hint = ctk.CTkLabel(self.src_detail, text="", font=F(12), text_color=MUTED,
                                        fg_color=CARD, corner_radius=10, height=40, anchor="w",
                                        wraplength=380, justify="left")
        self.lockable += [self.mon_menu, self.win_menu]

        # Video format
        s = section(sc, "Video format")
        grid = ctk.CTkFrame(s, fg_color="transparent")
        grid.pack(fill="x")
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1, uniform="fmt")
        self.fmt_cards = {
            "full": FormatCard(grid, "▭", "Normal", "Native size", lambda: self._mode_picked("full")),
            "reel": FormatCard(grid, "▯", "Reel only", "1080 × 1920", lambda: self._mode_picked("reel")),
            "both": FormatCard(grid, "▭▯", "Both", "Two files at once", lambda: self._mode_picked("both")),
        }
        for i, c in enumerate(self.fmt_cards.values()):
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 4, 0 if i == 2 else 4))
        row = ctk.CTkFrame(s, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(row, text="FPS", font=F(12), text_color=MUTED).pack(side="left", padx=(2, 8))
        self.fps_seg = segmented(row, ["24", "30", "60"], self._fps_picked)
        self.fps_seg.pack(side="left")
        self.quality = option_menu(row, ["Quality: High", "Quality: Medium", "Quality: Small files"],
                                   lambda _: self._changed(), width=180)
        self.quality.pack(side="right")
        self.lockable += [self.fps_seg, self.quality]

        # Reel camera
        s = section(sc, "Reel camera")
        rc = card(s)
        rc.pack(fill="x")
        inner = ctk.CTkFrame(rc, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=14)
        self.zone_canvas = tk.Canvas(inner, width=54, height=96, bg=CARD, highlightthickness=0)
        self.zone_canvas.pack(side="left")
        sliders = ctk.CTkFrame(inner, fg_color="transparent")
        sliders.pack(side="left", fill="x", expand=True, padx=(16, 0))
        self.zone_val = self._slider_row(sliders, "Still zone", 10, 60, 50, "zone")
        self.speed_val = self._slider_row(sliders, "Follow speed", 0.4, 3.0, 26, "speed")

        # Audio
        s = section(sc, "Audio")
        ac = card(s)
        ac.pack(fill="x")
        self.mic_row = ToggleRow(ac, "Mic", "Microphone", self.v["mic"], self._changed, first=True,
                                 sub="Headset or USB mic")
        self.mic_row.pack(fill="x")
        self.mic_menu = option_menu(self.mic_row.extra, ["Default microphone"], lambda _: self._changed())
        self.mic_menu.pack(fill="x", padx=14, pady=(0, 10))
        sys_sub = ("Needs the free BlackHole driver" if IS_MAC
                   else "What you hear: speakers or headphones")
        self.sys_row = ToggleRow(ac, "♪", "Computer sound", self.v["system"], self._changed, sub=sys_sub)
        self.sys_row.pack(fill="x")
        if IS_MAC:
            self.sys_menu = option_menu(self.sys_row.extra, ["No loopback device found"], lambda _: self._changed())
            self.sys_menu.pack(fill="x", padx=14, pady=(0, 10))
            self.lockable.append(self.sys_menu)
        self.lockable += [self.mic_row.switch, self.sys_row.switch, self.mic_menu]

        # On screen
        s = section(sc, "On screen")
        oc = card(s)
        oc.pack(fill="x")
        kr = ToggleRow(oc, "Ctrl", "Keyboard shortcuts", self.v["keys"], self._changed, first=True)
        kr.pack(fill="x")
        kx = ctk.CTkFrame(kr, fg_color="transparent")
        kx.pack(fill="x", padx=14, pady=(0, 10))
        self.corner = option_menu(kx, ["Bottom left", "Bottom right"], lambda _: self._changed(), width=150)
        self.corner.pack(side="left")
        ctk.CTkCheckBox(kx, text="Only combos (Ctrl / Alt / Shift)", variable=self.v["mods"],
                        command=self._changed, font=F(12), text_color=MUTED, fg_color=ACCENT,
                        hover_color=ACCENT, border_color="#3a404c", checkbox_width=18,
                        checkbox_height=18).pack(side="left", padx=12)
        ToggleRow(oc, "◎", "Mouse clicks & scrolls", self.v["mouse"], self._changed).pack(fill="x")
        ToggleRow(oc, "↖", "Mouse pointer", self.v["cursor"], self._changed).pack(fill="x")
        ToggleRow(oc, "▣", "Live preview window", self.v["preview"], self._changed).pack(fill="x")

        # Save to
        s = section(sc, "Save to")
        row = ctk.CTkFrame(s, fg_color="transparent")
        row.pack(fill="x")
        self.folder_lbl = ctk.CTkLabel(row, text="", font=F(13), text_color=TEXT, fg_color=CARD,
                                       corner_radius=10, height=40, anchor="w")
        self.folder_lbl.pack(side="left", fill="x", expand=True, ipadx=12)
        ctk.CTkButton(row, text="↗", width=40, height=40, corner_radius=10, fg_color="#242833",
                      hover_color=SEG, border_width=1, border_color="#2c313b", font=F(14),
                      command=self._open_folder).pack(side="right")
        self.change_btn = ctk.CTkButton(row, text="Change", width=80, height=40, corner_radius=10,
                                        fg_color="#242833", hover_color=SEG, border_width=1,
                                        border_color="#2c313b", font=F(13), command=self._browse)
        self.change_btn.pack(side="right", padx=8)
        self.lockable.append(self.change_btn)
        self.last_lbl = ctk.CTkLabel(s, text="", font=F(12), text_color=MUTED, anchor="w", cursor="hand2",
                                     wraplength=400, justify="left")
        self.last_lbl.pack(fill="x", pady=(6, 0))
        self.last_lbl.bind("<Button-1>", lambda e: self._open_folder(select_last=True))

        # App (behind the gear)
        self.app_section = section(sc, "App")
        apc = card(self.app_section)
        apc.pack(fill="x")
        ToggleRow(apc, "⊘", "Hide this panel from recordings", self.v["hide"], self._changed,
                  first=True).pack(fill="x")
        ToggleRow(apc, "▬", "Mini bar while recording", self.v["mini"], self._changed,
                  sub="Panel shrinks to a small bar with Stop / Pause").pack(fill="x")
        ToggleRow(apc, "F9", "Hotkeys", self.v["hotkeys"], self._changed,
                  sub="F9 record · F11 pause · F10 preview").pack(fill="x")
        up = ToggleRow(apc, "↻", "Check for updates on start", self.v["updates"], self._changed)
        up.pack(fill="x")
        ctk.CTkButton(up, text="Check now", height=34, corner_radius=8, fg_color="#242833",
                      hover_color=SEG, font=F(12), command=lambda: self.check_updates(silent=False)
                      ).pack(anchor="w", padx=14, pady=(0, 10))
        enc = ctk.CTkFrame(apc, fg_color="transparent")
        enc.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(enc, text="Encoder", font=F(13), text_color=TEXT).pack(side="left")
        self.encoder = option_menu(enc, ["Auto (GPU if available)", "CPU only"],
                                   lambda _: self._changed(), width=240)
        self.encoder.pack(side="right")
        ctk.CTkLabel(self.app_section, text=f"Reel Recorder v{__version__}", font=F(11),
                     text_color=MUTED, anchor="w").pack(fill="x", pady=(6, 10))
        self.app_section.pack_forget()

    def _slider_row(self, parent, label, lo, hi, steps, key):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.pack(fill="x", pady=(0, 8))
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=label, font=F(13), text_color=TEXT).pack(side="left")
        val = ctk.CTkLabel(top, text="", font=F(12), text_color=MUTED)
        val.pack(side="right")
        sl = ctk.CTkSlider(box, from_=lo, to=hi, number_of_steps=steps, height=16, button_color=ACCENT,
                           button_hover_color="#9db6ff", progress_color=ACCENT, fg_color="#2c313b",
                           command=lambda _v: self._changed())
        sl.pack(fill="x", pady=(6, 0))
        setattr(self, f"{key}_slider", sl)
        return val

    # ========================================================= load / save
    def _load_into_widgets(self) -> None:
        c = self.cfg
        self._monitors = list_monitors()
        names = [f"Monitor {i + 1}  ·  {w} × {h}" for i, (_, _, w, h) in enumerate(self._monitors)]
        self.mon_menu.configure(values=names)
        if not (0 <= c.monitor_index < len(names)):
            c.monitor_index = 0
        self.mon_menu.set(names[c.monitor_index])
        if c.window_title:
            self.win_menu.set(f"{c.window_title[:40]}  [{c.window_exe}]")
        self.src_seg.set({"screen": "Full screen", "active": "Active app", "window": "Pick window"}
                         .get(c.source, "Full screen"))
        self._show_source_detail()
        self._set_mode_cards()
        self.fps_seg.set(str(c.fps if c.fps in (24, 30, 60) else 30))
        self.quality.set({18: "Quality: High", 23: "Quality: Medium", 28: "Quality: Small files"}
                         .get(c.crf, "Quality: High"))
        self.zone_slider.set(c.reel_center_zone * 100)
        self.speed_slider.set(c.reel_follow_speed)
        v = self.v
        v["keys"].set(c.show_keystrokes)
        v["mods"].set(c.modifiers_only)
        v["mouse"].set(c.show_clicks or c.show_scrolls)
        v["cursor"].set(c.draw_cursor)
        v["preview"].set(c.preview)
        v["mic"].set(c.record_mic)
        v["system"].set(c.record_system)
        v["hide"].set(c.hide_panel_from_capture)
        v["mini"].set(c.mini_bar)
        v["hotkeys"].set(c.hotkeys_enabled)
        v["updates"].set(c.check_updates)
        self.corner.set("Bottom right" if c.overlay_corner == "bottom-right" else "Bottom left")
        self.encoder.set("CPU only" if c.encoder == "cpu" else "Auto (GPU if available)")
        self._update_labels()

    def _update_labels(self) -> None:
        c = self.cfg
        z = int(round(self.zone_slider.get()))
        self.zone_val.configure(text=f"middle {z}%")
        sp = self.speed_slider.get()
        self.speed_val.configure(text=f"{'Calm' if sp < 0.9 else 'Snappy' if sp > 1.8 else 'Smooth'}  {sp:.1f}")
        self._draw_zone(z / 100.0)
        self.folder_lbl.configure(text="   " + self._short_path(c.resolved_video_dir()))
        self.mic_row.extra.pack_forget()
        self.sys_row.extra.pack_forget()
        if c.record_mic:
            self.mic_row.extra.pack(fill="x")
        if c.record_system and IS_MAC:
            self.sys_row.extra.pack(fill="x")
        fmt = {"full": "Normal", "reel": "Reel", "both": "Normal + Reel"}[c.mode]
        extras = [n for n, on in (("mic", c.record_mic), ("sound", c.record_system)) if on]
        self._fmt_text = fmt + (" + " + " & ".join(extras) if extras else "")

    @staticmethod
    def _short_path(p: str) -> str:
        home = os.path.expanduser("~")
        if p.startswith(home):
            p = "~" + p[len(home):]
        parts = p.replace("\\", "/").split("/")
        return " › ".join(parts[-3:]) if len(parts) > 3 else " › ".join(parts)

    def _draw_zone(self, zone: float) -> None:
        cv = self.zone_canvas
        cv.delete("all")
        w, h = 54, 96
        cv.create_rectangle(1, 1, w - 1, h - 1, outline="#3a404c", width=1.5, fill=INSET)
        zw = w * zone
        x0 = (w - zw) / 2
        cv.create_rectangle(x0, 2, x0 + zw, h - 2, fill="#26304a", outline="")
        cv.create_line(x0, 2, x0, h - 2, fill=ACCENT, dash=(3, 2))
        cv.create_line(x0 + zw, 2, x0 + zw, h - 2, fill=ACCENT, dash=(3, 2))
        cx, cy = w / 2 - 2, h / 2 - 6
        cv.create_polygon(cx, cy, cx + 9, cy + 6, cx + 5, cy + 7, cx + 7, cy + 12, cx + 5, cy + 13,
                          cx + 3, cy + 8, cx, cy + 11, fill="#ffffff", outline="#14161b")

    def _changed(self, *_a) -> None:
        c, v = self.cfg, self.v
        c.fps = int(self.fps_seg.get() or 30)
        c.crf = {"Quality: High": 18, "Quality: Medium": 23, "Quality: Small files": 28}.get(self.quality.get(), 18)
        c.reel_center_zone = round(self.zone_slider.get() / 100.0, 2)
        c.reel_follow_speed = round(self.speed_slider.get(), 2)
        c.show_keystrokes = v["keys"].get()
        c.modifiers_only = v["mods"].get()
        c.overlay_corner = "bottom-right" if self.corner.get() == "Bottom right" else "bottom-left"
        c.show_clicks = c.show_scrolls = v["mouse"].get()
        c.draw_cursor = v["cursor"].get()
        c.preview = v["preview"].get()
        c.record_mic = v["mic"].get()
        c.record_system = v["system"].get()
        mic = self.mic_menu.get()
        c.mic_device = "" if mic.startswith("Default") else mic
        if IS_MAC:
            dev = self.sys_menu.get()
            c.system_device = "" if dev.startswith("No ") else dev
        c.hide_panel_from_capture = v["hide"].get()
        c.mini_bar = v["mini"].get()
        c.hotkeys_enabled = v["hotkeys"].get()
        c.check_updates = v["updates"].get()
        c.encoder = "cpu" if self.encoder.get() == "CPU only" else "auto"
        self.keys_hint.configure(text=HOTKEY_HINT if c.hotkeys_enabled else "Hotkeys off")
        self._update_labels()
        self._apply_capture_exclusion()
        self._save()

    def _save(self) -> None:
        try:
            settings.save(self.cfg)
        except OSError as exc:
            print(f"[app] could not save settings: {exc}")

    # ============================================================ handlers
    def _source_picked(self, value: str) -> None:
        self.cfg.source = {"Full screen": "screen", "Active app": "active", "Pick window": "window"}[value]
        self._show_source_detail()
        if self.cfg.source == "window" and not self._windows:
            self._refresh_windows()
        self._changed()

    def _show_source_detail(self) -> None:
        for w in (self.mon_menu, self.win_row, self.active_hint):
            w.pack_forget()
        if self.cfg.source == "screen":
            self.mon_menu.pack(fill="x")
        elif self.cfg.source == "window":
            self.win_row.pack(fill="x")
        else:
            self.active_hint.pack(fill="x", ipadx=12)

    def _monitor_picked(self, value: str) -> None:
        try:
            self.cfg.monitor_index = self.mon_menu.cget("values").index(value)
        except ValueError:
            self.cfg.monitor_index = 0
        self._changed()

    def _refresh_windows(self) -> None:
        self._windows = plat.list_windows()
        vals = [f"{t[:40]}  [{e}]" for _, t, e in self._windows] or ["No windows found"]
        self.win_menu.configure(values=vals)

    def _window_picked(self, value: str) -> None:
        vals = [f"{t[:40]}  [{e}]" for _, t, e in self._windows]
        if value in vals:
            hwnd, title, exe = self._windows[vals.index(value)]
            self.cfg.window_title, self.cfg.window_exe = title, exe
            self.recorder.set_window(hwnd)
        self._changed()

    def _mode_picked(self, mode: str) -> None:
        if self.recorder.recording:
            return
        self.cfg.mode = mode
        self._set_mode_cards()
        self._changed()

    def _set_mode_cards(self) -> None:
        for k, c in self.fmt_cards.items():
            c.set_selected(k == self.cfg.mode)

    def _fps_picked(self, _v) -> None:
        self._changed()

    def _browse(self) -> None:
        folder = filedialog.askdirectory(initialdir=self.cfg.resolved_video_dir(), title="Save videos to")
        if folder:
            self.cfg.video_dir = os.path.normpath(folder)
            self._update_labels()
            self._save()

    def _open_folder(self, select_last: bool = False) -> None:
        folder = self.cfg.resolved_video_dir()
        os.makedirs(folder, exist_ok=True)
        last = self.recorder.last_files[0] if self.recorder.last_files else ""
        if select_last and last and os.path.exists(last):
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(last)])
            elif IS_MAC:
                subprocess.Popen(["open", "-R", last])
            else:
                _open_path(folder)
        else:
            _open_path(folder)

    def _toggle_app_section(self) -> None:
        if self.app_section.winfo_ismapped():
            self.app_section.pack_forget()
        else:
            self.app_section.pack(fill="x", padx=16, pady=(14, 0))
            self.root.after(50, lambda: self.scroll._parent_canvas.yview_moveto(1.0))

    def _load_audio_devices(self) -> None:
        mics = audio.list_microphones()
        loops = audio.mac_loopback_candidates() if IS_MAC else []
        self.root.after(0, lambda: self._set_audio_devices(mics, loops))

    def _set_audio_devices(self, mics, loops) -> None:
        self._mics = mics
        self.mic_menu.configure(values=["Default microphone"] + mics)
        self.mic_menu.set(self.cfg.mic_device if self.cfg.mic_device in mics else "Default microphone")
        if IS_MAC:
            self.sys_menu.configure(values=loops or ["No loopback device found"])
            self.sys_menu.set(self.cfg.system_device if self.cfg.system_device in loops
                              else (loops[0] if loops else "No loopback device found"))

    def _apply_capture_exclusion(self) -> None:
        hide = self.cfg.hide_panel_from_capture
        for w in (self.root, self.mini, self.preview_win):
            if w is not None:
                try:
                    plat.set_exclude_from_capture(_hwnd_of(w), hide or w is not self.root)
                except Exception:  # noqa: BLE001
                    pass

    # ========================================================= mac access
    def _mac_permissions(self) -> None:
        import inputhooks

        missing = inputhooks.permission_problems()
        if not missing:
            return
        inputhooks.request_permissions()  # macOS shows its own prompts
        msg = ("Reel Recorder needs these switched on in System Settings → Privacy & Security:\n\n"
               + "\n".join(f"  •  {m}" for m in missing + (["Accessibility"] if "Input Monitoring" in missing else []))
               + "\n\nScreen Recording lets it capture the screen; Input Monitoring and Accessibility "
               "power the hotkeys, on-screen keys and clicks.\n\nAfter switching them on, quit Reel Recorder "
               "and open it again.\n\nOpen System Settings now?")
        if messagebox.askyesno(APP_NAME, msg):
            pane = "Privacy_ScreenCapture" if "Screen Recording" in missing else "Privacy_ListenEvent"
            subprocess.Popen(["open", f"x-apple.systempreferences:com.apple.preference.security?{pane}"])

    # ============================================================= hotkeys
    def _start_hotkeys(self) -> None:
        from inputhooks import keyboard

        def on_press(key):
            if not self.cfg.hotkeys_enabled:
                return
            name = getattr(key, "name", None)
            if name == self.cfg.start_stop_key:
                self.recorder.toggle()
            elif name == self.cfg.pause_key:
                self.recorder.toggle_pause()
            elif name == self.cfg.preview_toggle_key:
                self.recorder.toggle_preview()

        self._hotkeys = keyboard.Listener(on_press=on_press)
        self._hotkeys.daemon = True
        self._hotkeys.start()

    # ======================================================== status loop
    def _tick(self) -> None:
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._on_event(ev)
        rec = self.recorder
        t = int(rec.elapsed)
        clock = f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"
        self.timer.configure(text=clock)
        if rec.recording:
            fps = rec.capture_fps
            slow = fps and fps < self.cfg.fps * 0.8
            if rec.paused:
                txt, col = "Paused. F11 to resume", "#ffb454"
            else:
                txt, col = "Recording" + (f" · capturing {fps:.0f} fps" if slow else ""), RED
            self.status.configure(text=txt, text_color=col)
        elif rec.saving:
            self.status.configure(text="Saving…", text_color=MUTED)
        elif rec.error:
            self.status.configure(text=rec.error[:120], text_color=RED)
        else:
            self.status.configure(text="Ready. Press Record or F9" if self.cfg.hotkeys_enabled
                                  else "Ready. Press Record", text_color=MUTED)

        if self.cfg.source == "active" and not rec.recording:
            hw = rec.tracker.last
            name = plat.window_title(hw)[:44] if hw else ""
            self.active_hint.configure(
                text=f"   Will record: {name}" if name else "   Click into the app you want, then press F9")
            src = name or "the app you click into"
        else:
            src = rec.source_label or ""
        self.info.configure(text=f"   {src}  →  {getattr(self, '_fmt_text', '')}")
        if self.mini is not None:
            self._mini_update(clock)
        self.root.after(250, self._tick)

    def _on_event(self, ev: str) -> None:
        rec = self.recorder
        if ev == "started":
            self.rec_btn.configure(fg_color="#2a2e37", hover_color="#343945", border_color="#3a404c")
            self.rec_dot.configure(text="■", fg_color="#2a2e37", text_color=RED)
            self.pause_btn.configure(state="normal", text_color=TEXT)
            for w in self.lockable:
                try:
                    w.configure(state="disabled")
                except Exception:  # noqa: BLE001
                    pass
            if self.cfg.mini_bar:
                self._show_mini()
        elif ev in ("stopped", "saving"):
            self.rec_btn.configure(fg_color=RED, hover_color=RED_HOVER, border_color="#3a1f25")
            self.rec_dot.configure(text="●", fg_color=RED, text_color="#ffffff")
            self.pause_btn.configure(state="disabled", text="❚❚", text_color="#6d7480")
            for w in self.lockable:
                try:
                    w.configure(state="normal")
                except Exception:  # noqa: BLE001
                    pass
            self._hide_mini()
            if ev == "stopped" and rec.last_files:
                names = "  +  ".join(os.path.basename(f) for f in rec.last_files)
                self.last_lbl.configure(text=f"Last: {names}  ·  Show")
        elif ev == "paused":
            self.pause_btn.configure(text="▶")
        elif ev == "resumed":
            self.pause_btn.configure(text="❚❚")
        elif ev == "preview":
            self.v["preview"].set(self.cfg.preview)
            self._save()

    # ============================================================ mini bar
    def _show_mini(self) -> None:
        if self.mini is not None:
            return
        bar = ctk.CTkToplevel(self.root)
        bar.overrideredirect(True)
        bar.attributes("-topmost", True)
        if sys.platform == "win32":
            bar.configure(fg_color="#000001")
            bar.attributes("-transparentcolor", "#000001")
        else:
            bar.configure(fg_color=BG)
        pill = ctk.CTkFrame(bar, fg_color=BG, border_color="#2a2e37", border_width=1, corner_radius=32,
                            height=64)
        pill.pack(fill="both", expand=True)
        ctk.CTkLabel(pill, text="●", text_color=RED, font=ctk.CTkFont(size=16)).pack(side="left", padx=(20, 10))
        col = ctk.CTkFrame(pill, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True, pady=8)
        self._mini_time = ctk.CTkLabel(col, text="00:00", font=F(20, "bold"), text_color=TEXT, anchor="w",
                                       height=22)
        self._mini_time.pack(fill="x")
        self._mini_sub = ctk.CTkLabel(col, text=self._fmt_text, font=F(11), text_color=MUTED, anchor="w",
                                      height=14)
        self._mini_sub.pack(fill="x")
        ctk.CTkButton(pill, text="⌃", width=40, height=40, corner_radius=20, fg_color="transparent",
                      hover_color=HOVER, text_color=MUTED, font=F(14), command=self._expand_from_mini
                      ).pack(side="right", padx=(4, 12))
        ctk.CTkButton(pill, text="■  Stop", width=84, height=42, corner_radius=21, fg_color=RED,
                      hover_color=RED_HOVER, font=F(13, "bold"), command=self.recorder.toggle
                      ).pack(side="right", padx=4)
        self._mini_pause = ctk.CTkButton(pill, text="❚❚", width=42, height=42, corner_radius=21,
                                         fg_color="#20242c", hover_color=HOVER, border_width=1,
                                         border_color="#2c313b", font=F(12, "bold"),
                                         command=self.recorder.toggle_pause)
        self._mini_pause.pack(side="right", padx=4)

        def start_drag(e):
            bar._drag = (e.x_root - bar.winfo_x(), e.y_root - bar.winfo_y())

        def drag(e):
            dx, dy = getattr(bar, "_drag", (0, 0))
            bar.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

        for w in (pill, col, self._mini_time, self._mini_sub):
            w.bind("<ButtonPress-1>", start_drag)
            w.bind("<B1-Motion>", drag)
        scale = ctk.ScalingTracker.get_window_scaling(self.root) or 1.0
        sw = int(self.root.winfo_screenwidth() / scale)
        bar.geometry(f"400x64+{int((sw - 400) / 2)}+24")
        self.mini = bar
        self.root.withdraw()
        self.root.after(300, self._apply_capture_exclusion)

    def _mini_update(self, clock: str) -> None:
        try:
            self._mini_time.configure(text=clock if not self.recorder.paused else f"{clock}  paused")
            self._mini_pause.configure(text="▶" if self.recorder.paused else "❚❚")
        except Exception:  # noqa: BLE001
            pass

    def _expand_from_mini(self) -> None:
        self._hide_mini()

    def _hide_mini(self) -> None:
        if self.mini is not None:
            try:
                self.mini.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.mini = None
        if self.root.state() == "withdrawn":
            self.root.deiconify()

    # ============================================================= preview
    def _preview_tick(self) -> None:
        rec = self.recorder
        if self.cfg.preview:
            img = rec.preview_image
            if img is not None and rec.preview_seq != self._preview_seq:
                self._preview_seq = rec.preview_seq
                self._show_preview_image(img)
        elif self.preview_win is not None:
            self._close_preview(user=False)
        self.root.after(66, self._preview_tick)

    def _show_preview_image(self, bgr) -> None:
        from PIL import Image, ImageTk

        if self.preview_win is None:
            win = ctk.CTkToplevel(self.root)
            win.title(f"{APP_NAME} · Preview")
            win.configure(fg_color="#0b0c10")
            win.protocol("WM_DELETE_WINDOW", lambda: self._close_preview(user=True))
            self._preview_lbl = tk.Label(win, bg="#0b0c10", bd=0)
            self._preview_lbl.pack()
            self.preview_win = win
            self.root.after(300, self._apply_capture_exclusion)
        rgb = bgr[:, :, ::-1]
        photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self._preview_lbl.configure(image=photo)
        self._preview_lbl.image = photo

    def _close_preview(self, user: bool) -> None:
        if self.preview_win is not None:
            try:
                self.preview_win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.preview_win = None
        if user:
            self.cfg.preview = False
            self.v["preview"].set(False)
            self._save()

    # ============================================================= updates
    def check_updates(self, silent: bool) -> None:
        def work():
            try:
                rel = updater.fetch_latest()
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if not silent:
                    self.root.after(0, lambda: messagebox.showwarning(APP_NAME, f"Couldn't check for updates:\n{msg}"))
                return
            self.root.after(0, lambda: self._offer_update(rel, silent))

        threading.Thread(target=work, daemon=True).start()

    def _footer_update_click(self) -> None:
        if self._update_rel is not None:
            self._offer_update(self._update_rel, silent=False)
        else:
            self.check_updates(silent=False)

    def _offer_update(self, rel, silent: bool) -> None:
        if rel is None or not rel.version or not updater.is_newer(rel.version):
            self.update_lbl.configure(text="●  Up to date", text_color=MUTED)
            if not silent:
                messagebox.showinfo(APP_NAME, f"You're on the latest version (v{__version__}).")
            return
        self._update_rel = rel
        self.update_lbl.configure(text=f"●  Update to v{rel.version}", text_color=ACCENT)
        if self.recorder.recording:
            return  # never interrupt a recording
        msg = f"Version {rel.version} is available (you have {__version__})."
        if rel.notes:
            msg += "\n\n" + rel.notes[:600]
        if not (updater.is_frozen() and rel.url):
            if messagebox.askyesno(APP_NAME, msg + "\n\nOpen the download page?"):
                webbrowser.open(rel.page)
            return
        tail = ("\n\nDownload it now? The disk image opens; drag Reel Recorder into Applications."
                if IS_MAC else "\n\nInstall it now? Reel Recorder will restart.")
        if not messagebox.askyesno(APP_NAME, msg + tail):
            return
        self.status.configure(text="Downloading update…", text_color=MUTED)

        def work():
            try:
                path = updater.download(rel.url, lambda p: self.root.after(
                    0, lambda: self.status.configure(text=f"Downloading update… {int(p * 100)}%")))
                updater.run_installer(path)
                self.root.after(0, self.quit)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                self.root.after(0, lambda: messagebox.showerror(APP_NAME, f"Update failed:\n{msg}"))

        threading.Thread(target=work, daemon=True).start()

    # ================================================================ quit
    def quit(self) -> None:
        if self.recorder.recording:
            if not messagebox.askyesno(APP_NAME, "A recording is running. Stop it, save, and quit?"):
                return
        self._save()
        self.stop_event.set()
        self.engine.join(timeout=90)  # lets the files finish saving
        if self._hotkeys is not None:
            self._hotkeys.stop()
        release_all()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    if "--selftest" in sys.argv:
        import selftest

        _setup_logging()
        code = selftest.run()
        sys.stdout.flush()
        os._exit(code)
    _setup_logging()
    print(f"[app] {APP_NAME} v{__version__} starting")
    App().run()


if __name__ == "__main__":
    main()
