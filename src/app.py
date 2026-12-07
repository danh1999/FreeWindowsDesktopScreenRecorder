"""Reel Recorder - Windows app with a settings panel.

Run from source:  python src/app.py
Installed:        Start menu -> Reel Recorder
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import webbrowser

import winutil

winutil.set_dpi_aware()  # must happen before Tk / capture start

import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402

import settings  # noqa: E402
import updater  # noqa: E402
from capture import list_monitors, release_all  # noqa: E402
from recorder import Recorder  # noqa: E402
from version import __version__  # noqa: E402

APP_NAME = "Reel Recorder"


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return os.path.join(base, rel)


def _setup_logging() -> None:
    # A windowed exe has no console; keep a log for troubleshooting.
    if sys.stdout is None or sys.stderr is None or updater.is_frozen():
        try:
            log = open(os.path.join(settings.app_data_dir(), "log.txt"), "a", buffering=1, encoding="utf-8")
            sys.stdout = sys.stderr = log
        except OSError:
            pass


class App:
    def __init__(self) -> None:
        self.cfg = settings.load()
        self.events: "queue.Queue[str]" = queue.Queue()
        self.recorder = Recorder(self.cfg)
        self.recorder.on_event = self.events.put
        self.stop_event = threading.Event()
        self._windows: list = []
        self._hotkeys = None

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME}  v{__version__}")
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(resource_path(os.path.join("assets", "icon.ico")))
        except tk.TclError:
            pass
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Head.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Status.TLabel", font=("Segoe UI", 10))
        style.configure("Small.TLabel", foreground="#666")

        self._build()
        self._load_into_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        self.engine = threading.Thread(target=self.recorder.run, args=(self.stop_event.is_set,),
                                       daemon=True, name="engine")
        self.engine.start()
        self._start_hotkeys()
        self.root.after(300, self._apply_capture_exclusion)
        self.root.after(200, self._tick)
        if self.cfg.check_updates:
            self.root.after(2500, lambda: self.check_updates(silent=True))

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        r = self.root
        pad = {"padx": 10, "pady": (8, 0)}
        outer = ttk.Frame(r, padding=(4, 4, 4, 10))
        outer.grid(sticky="nsew")

        # --- record controls ---
        top = ttk.Frame(outer)
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))
        self.rec_btn = tk.Button(top, text="●  Record  (F9)", width=17, font=("Segoe UI", 11, "bold"),
                                 bg="#d93025", fg="white", activebackground="#b3261e",
                                 activeforeground="white", relief="flat", command=self.recorder.toggle)
        self.rec_btn.grid(row=0, column=0, padx=(0, 6), ipady=4)
        self.pause_btn = ttk.Button(top, text="❚❚ Pause (F11)", command=self.recorder.toggle_pause,
                                    state="disabled")
        self.pause_btn.grid(row=0, column=1, ipady=3)
        self.status = ttk.Label(outer, text="Ready", style="Status.TLabel")
        self.status.grid(row=1, column=0, sticky="w", padx=12, pady=(4, 0))
        self.source_lbl = ttk.Label(outer, text="", style="Small.TLabel")
        self.source_lbl.grid(row=2, column=0, sticky="w", padx=12)

        self.settings_widgets: list = []

        def track(w):
            self.settings_widgets.append(w)
            return w

        # --- capture ---
        cap = ttk.LabelFrame(outer, text="What to record", style="Head.TLabelframe", padding=8)
        cap.grid(row=3, column=0, sticky="ew", **pad)
        self.v_source = tk.StringVar()
        self.v_monitor = tk.StringVar()
        self.v_window = tk.StringVar()
        track(ttk.Radiobutton(cap, text="Full screen", value="screen", variable=self.v_source,
                              command=self._changed)).grid(row=0, column=0, sticky="w")
        self.mon_cb = track(ttk.Combobox(cap, textvariable=self.v_monitor, state="readonly", width=26))
        self.mon_cb.grid(row=0, column=1, sticky="w", padx=6)
        self.mon_cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        track(ttk.Radiobutton(cap, text="Active program  (the app you were last using, e.g. Chrome)",
                              value="active", variable=self.v_source, command=self._changed)
              ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        track(ttk.Radiobutton(cap, text="Specific window", value="window", variable=self.v_source,
                              command=self._changed)).grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.win_cb = track(ttk.Combobox(cap, textvariable=self.v_window, state="readonly", width=26,
                                         postcommand=self._refresh_windows))
        self.win_cb.grid(row=2, column=1, sticky="w", padx=6, pady=(4, 0))
        self.win_cb.bind("<<ComboboxSelected>>", lambda e: self._window_picked())

        # --- format ---
        fmt = ttk.LabelFrame(outer, text="Video format", style="Head.TLabelframe", padding=8)
        fmt.grid(row=4, column=0, sticky="ew", **pad)
        self.v_mode = tk.StringVar()
        for i, (val, txt) in enumerate((("full", "Normal size"), ("reel", "Instagram Reel 9:16 only"),
                                        ("both", "Both at the same time"))):
            track(ttk.Radiobutton(fmt, text=txt, value=val, variable=self.v_mode, command=self._changed)
                  ).grid(row=0, column=i, sticky="w", padx=(0, 10))
        row = ttk.Frame(fmt)
        row.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(row, text="FPS").pack(side="left")
        self.v_fps = tk.StringVar()
        self.fps_cb = track(ttk.Combobox(row, textvariable=self.v_fps, values=("24", "30", "60"),
                                         state="readonly", width=4))
        self.fps_cb.pack(side="left", padx=(4, 14))
        self.fps_cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        ttk.Label(row, text="Quality").pack(side="left")
        self.v_quality = tk.StringVar()
        self.q_cb = track(ttk.Combobox(row, textvariable=self.v_quality, state="readonly", width=16,
                                       values=("High (bigger files)", "Medium", "Small files")))
        self.q_cb.pack(side="left", padx=4)
        self.q_cb.bind("<<ComboboxSelected>>", lambda e: self._changed())

        reel = ttk.Frame(fmt)
        reel.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(reel, text="Reel: still zone").grid(row=0, column=0, sticky="w")
        self.v_zone = tk.DoubleVar()
        ttk.Scale(reel, from_=10, to=60, variable=self.v_zone, length=150,
                  command=lambda e: self._changed()).grid(row=0, column=1, padx=6)
        self.zone_lbl = ttk.Label(reel, width=12)
        self.zone_lbl.grid(row=0, column=2, sticky="w")
        ttk.Label(reel, text="Reel: follow speed").grid(row=1, column=0, sticky="w")
        self.v_speed = tk.DoubleVar()
        ttk.Scale(reel, from_=0.4, to=3.0, variable=self.v_speed, length=150,
                  command=lambda e: self._changed()).grid(row=1, column=1, padx=6)
        self.speed_lbl = ttk.Label(reel, width=12)
        self.speed_lbl.grid(row=1, column=2, sticky="w")

        # --- overlays ---
        ov = ttk.LabelFrame(outer, text="On-screen extras", style="Head.TLabelframe", padding=8)
        ov.grid(row=5, column=0, sticky="ew", **pad)
        self.v_keys = tk.BooleanVar()
        self.v_mods = tk.BooleanVar()
        self.v_mouse = tk.BooleanVar()
        self.v_cursor = tk.BooleanVar()
        self.v_corner = tk.StringVar()
        ttk.Checkbutton(ov, text="Show keyboard shortcuts", variable=self.v_keys,
                        command=self._changed).grid(row=0, column=0, sticky="w")
        cb = ttk.Combobox(ov, textvariable=self.v_corner, values=("bottom-left", "bottom-right"),
                          state="readonly", width=12)
        cb.grid(row=0, column=1, sticky="w", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        ttk.Checkbutton(ov, text="Only combos (Ctrl / Alt / Shift / Win + key)", variable=self.v_mods,
                        command=self._changed).grid(row=1, column=0, columnspan=2, sticky="w", padx=(20, 0))
        ttk.Checkbutton(ov, text="Show mouse clicks & scrolls", variable=self.v_mouse,
                        command=self._changed).grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Checkbutton(ov, text="Draw mouse pointer", variable=self.v_cursor,
                        command=self._changed).grid(row=3, column=0, sticky="w", pady=(4, 0))

        # --- preview ---
        pv = ttk.LabelFrame(outer, text="Preview", style="Head.TLabelframe", padding=8)
        pv.grid(row=6, column=0, sticky="ew", **pad)
        self.v_preview = tk.BooleanVar()
        ttk.Checkbutton(pv, text="Show live preview window  (F10)", variable=self.v_preview,
                        command=self._changed).grid(row=0, column=0, sticky="w")

        # --- output folder ---
        of = ttk.LabelFrame(outer, text="Save videos to", style="Head.TLabelframe", padding=8)
        of.grid(row=7, column=0, sticky="ew", **pad)
        self.v_folder = tk.StringVar()
        ttk.Entry(of, textvariable=self.v_folder, width=44, state="readonly").grid(row=0, column=0, sticky="w")
        track(ttk.Button(of, text="Browse…", command=self._browse)).grid(row=0, column=1, padx=4)
        ttk.Button(of, text="Open", command=self._open_folder).grid(row=0, column=2)
        self.last_lbl = ttk.Label(of, text="", style="Small.TLabel", cursor="hand2")
        self.last_lbl.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.last_lbl.bind("<Button-1>", lambda e: self._open_folder(select_last=True))

        # --- app ---
        ap = ttk.LabelFrame(outer, text="App", style="Head.TLabelframe", padding=8)
        ap.grid(row=8, column=0, sticky="ew", **pad)
        self.v_hide = tk.BooleanVar()
        self.v_minimise = tk.BooleanVar()
        self.v_hotkeys = tk.BooleanVar()
        self.v_updates = tk.BooleanVar()
        ttk.Checkbutton(ap, text="Hide this panel and the preview from recordings", variable=self.v_hide,
                        command=self._changed).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(ap, text="Minimise this panel when recording starts", variable=self.v_minimise,
                        command=self._changed).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(ap, text="Hotkeys: F9 record/stop, F11 pause, F10 preview", variable=self.v_hotkeys,
                        command=self._changed).grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(ap, text="Check for updates on start", variable=self.v_updates,
                        command=self._changed).grid(row=3, column=0, sticky="w")
        ttk.Button(ap, text="Check now", command=lambda: self.check_updates(silent=False)
                   ).grid(row=3, column=1, sticky="e")

    def _load_into_widgets(self) -> None:
        c = self.cfg
        self._monitors = list_monitors()
        self.mon_cb["values"] = [f"Monitor {i + 1}  ({w}x{h})" for i, (_, _, w, h) in enumerate(self._monitors)]
        if not (0 <= c.monitor_index < len(self._monitors)):
            c.monitor_index = 0
        self.mon_cb.current(c.monitor_index)
        self.v_source.set(c.source if c.source in ("screen", "active", "window") else "screen")
        if c.window_title:
            self.v_window.set(f"{c.window_title[:50]}  [{c.window_exe}]")
        self.v_mode.set(c.mode if c.mode in ("full", "reel", "both") else "full")
        self.v_fps.set(str(c.fps if c.fps in (24, 30, 60) else 30))
        self.v_quality.set({18: "High (bigger files)", 23: "Medium", 28: "Small files"}.get(c.crf, "High (bigger files)"))
        self.v_zone.set(c.reel_center_zone * 100)
        self.v_speed.set(c.reel_follow_speed)
        self.v_keys.set(c.show_keystrokes)
        self.v_mods.set(c.modifiers_only)
        self.v_corner.set(c.overlay_corner)
        self.v_mouse.set(c.show_clicks or c.show_scrolls)
        self.v_cursor.set(c.draw_cursor)
        self.v_preview.set(c.preview)
        self.v_folder.set(c.resolved_video_dir())
        self.v_hide.set(c.hide_panel_from_capture)
        self.v_minimise.set(c.minimise_on_record)
        self.v_hotkeys.set(c.hotkeys_enabled)
        self.v_updates.set(c.check_updates)
        self._update_labels()

    def _update_labels(self) -> None:
        self.zone_lbl.config(text=f"middle {int(self.v_zone.get())}%")
        self.speed_lbl.config(text=f"{self.v_speed.get():.1f}  ({'calm' if self.v_speed.get() < 1 else 'snappy' if self.v_speed.get() > 1.8 else 'smooth'})")

    def _changed(self) -> None:
        c = self.cfg
        c.source = self.v_source.get()
        c.monitor_index = max(0, self.mon_cb.current())
        c.mode = self.v_mode.get()
        c.fps = int(self.v_fps.get() or 30)
        c.crf = {"High (bigger files)": 18, "Medium": 23, "Small files": 28}.get(self.v_quality.get(), 18)
        c.reel_center_zone = round(self.v_zone.get() / 100.0, 2)
        c.reel_follow_speed = round(self.v_speed.get(), 2)
        c.show_keystrokes = self.v_keys.get()
        c.modifiers_only = self.v_mods.get()
        c.overlay_corner = self.v_corner.get()
        c.show_clicks = c.show_scrolls = self.v_mouse.get()
        c.draw_cursor = self.v_cursor.get()
        c.preview = self.v_preview.get()
        c.hide_panel_from_capture = self.v_hide.get()
        c.minimise_on_record = self.v_minimise.get()
        c.hotkeys_enabled = self.v_hotkeys.get()
        c.check_updates = self.v_updates.get()
        self._update_labels()
        self._apply_capture_exclusion()
        self._save()

    def _save(self) -> None:
        try:
            settings.save(self.cfg)
        except OSError as exc:
            print(f"[app] could not save settings: {exc}")

    def _refresh_windows(self) -> None:
        self._windows = winutil.list_windows()
        self.win_cb["values"] = [f"{t[:50]}  [{e}]" for _, t, e in self._windows]

    def _window_picked(self) -> None:
        i = self.win_cb.current()
        if 0 <= i < len(self._windows):
            hwnd, title, exe = self._windows[i]
            self.cfg.window_title, self.cfg.window_exe = title, exe
            self.recorder.set_window(hwnd)
        self.v_source.set("window")
        self._changed()

    def _browse(self) -> None:
        folder = filedialog.askdirectory(initialdir=self.cfg.resolved_video_dir(), title="Save videos to")
        if folder:
            self.cfg.video_dir = os.path.normpath(folder)
            self.v_folder.set(self.cfg.video_dir)
            self._save()

    def _open_folder(self, select_last: bool = False) -> None:
        folder = self.cfg.resolved_video_dir()
        os.makedirs(folder, exist_ok=True)
        if select_last and self.recorder.last_files and os.path.exists(self.recorder.last_files[0]):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.recorder.last_files[0])])
        else:
            os.startfile(folder)  # type: ignore[attr-defined]

    def _apply_capture_exclusion(self) -> None:
        try:
            hwnd = int(self.root.wm_frame(), 16)
        except (tk.TclError, ValueError):
            return
        winutil.set_exclude_from_capture(hwnd, self.cfg.hide_panel_from_capture)

    # ------------------------------------------------------------ hotkeys
    def _start_hotkeys(self) -> None:
        from pynput import keyboard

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

    # ------------------------------------------------------------- status
    def _tick(self) -> None:
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._on_event(ev)
        rec = self.recorder
        if rec.recording:
            t = int(rec.elapsed)
            state = "PAUSED" if rec.paused else "REC"
            names = ", ".join(f"{tr.name} {tr.width}x{tr.height}" for tr in rec.tracks)
            self.status.config(text=f"{state}  {t // 60:02d}:{t % 60:02d}   ({names})",
                               foreground="#b3261e" if not rec.paused else "#b06000")
        elif rec.error:
            self.status.config(text=rec.error[:90], foreground="#b3261e")
        else:
            self.status.config(text="Ready - press Record or F9", foreground="")
        if self.cfg.source == "active" and not rec.recording:
            hw = rec.tracker.last
            label = (winutil.window_title(hw)[:60] if hw else "click into the program you want to record")
            self.source_lbl.config(text=f"Will record: {label}")
        else:
            self.source_lbl.config(text=f"Source: {rec.source_label}" if rec.source_label else "")
        self.root.after(250, self._tick)

    def _on_event(self, ev: str) -> None:
        rec = self.recorder
        if ev == "started":
            self.rec_btn.config(text="■  Stop  (F9)", bg="#333", activebackground="#111")
            self.pause_btn.config(state="normal")
            for w in self.settings_widgets:
                try:
                    w.config(state="disabled")
                except tk.TclError:
                    pass
            if self.cfg.minimise_on_record:
                self.root.iconify()
        elif ev == "stopped":
            self.rec_btn.config(text="●  Record  (F9)", bg="#d93025", activebackground="#b3261e")
            self.pause_btn.config(state="disabled", text="❚❚ Pause (F11)")
            for w in self.settings_widgets:
                try:
                    w.config(state="readonly" if isinstance(w, ttk.Combobox) else "normal")
                except tk.TclError:
                    pass
            if rec.last_files:
                names = "  +  ".join(os.path.basename(f) for f in rec.last_files)
                self.last_lbl.config(text=f"Saved: {names}   (click to show)")
        elif ev == "paused":
            self.pause_btn.config(text="▶ Resume (F11)")
        elif ev == "resumed":
            self.pause_btn.config(text="❚❚ Pause (F11)")
        elif ev == "preview":
            self.v_preview.set(self.cfg.preview)
            self._save()

    # ------------------------------------------------------------- update
    def check_updates(self, silent: bool) -> None:
        def work():
            try:
                rel = updater.fetch_latest()
            except Exception as exc:  # noqa: BLE001
                if not silent:
                    self.root.after(0, lambda: messagebox.showwarning(
                        APP_NAME, f"Couldn't check for updates:\n{exc}"))
                return
            self.root.after(0, lambda: self._offer_update(rel, silent))

        threading.Thread(target=work, daemon=True).start()

    def _offer_update(self, rel, silent: bool) -> None:
        if rel is None or not rel.version or not updater.is_newer(rel.version):
            if not silent:
                messagebox.showinfo(APP_NAME, f"You're on the latest version (v{__version__}).")
            return
        if self.recorder.recording:
            return  # never interrupt a recording; it'll be offered next start
        msg = f"Version {rel.version} is available (you have {__version__})."
        if rel.notes:
            msg += "\n\n" + rel.notes[:600]
        if not (updater.is_frozen() and rel.url):
            if messagebox.askyesno(APP_NAME, msg + "\n\nOpen the download page?"):
                webbrowser.open(rel.page)
            return
        if not messagebox.askyesno(APP_NAME, msg + "\n\nInstall it now? Reel Recorder will restart."):
            return
        self.status.config(text="Downloading update…", foreground="")

        def work():
            try:
                path = updater.download(rel.url, lambda p: self.root.after(
                    0, lambda: self.status.config(text=f"Downloading update… {int(p * 100)}%")))
                updater.run_installer(path)
                self.root.after(0, self.quit)
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, lambda: messagebox.showerror(APP_NAME, f"Update failed:\n{exc}"))

        threading.Thread(target=work, daemon=True).start()

    # --------------------------------------------------------------- quit
    def quit(self) -> None:
        if self.recorder.recording:
            if not messagebox.askyesno(APP_NAME, "A recording is running. Stop it, save, and quit?"):
                return
        self._save()
        self.stop_event.set()
        self.engine.join(timeout=40)  # lets ffmpeg finish writing the file
        if self._hotkeys is not None:
            self._hotkeys.stop()
        release_all()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    _setup_logging()
    print(f"[app] {APP_NAME} v{__version__} starting")
    App().run()


if __name__ == "__main__":
    main()
