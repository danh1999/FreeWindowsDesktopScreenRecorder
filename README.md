<p align="center"><img src="assets/icon.png" width="128" alt="Reel Recorder icon"></p>

# Reel Recorder: free Windows desktop screen recorder

A Windows screen recorder with a small settings panel. It records your **full screen** or **just one program** (Chrome, Photoshop…), in **normal size**, a **vertical 1080×1920 Instagram Reel** that follows your mouse, or **both at once**. Keyboard shortcuts and mouse clicks can show on screen. Installed copies **update themselves** from GitHub Releases.

## Install

1. Open **[Releases](https://github.com/danh1999/FreeWindowsDesktopScreenRecorder/releases)** and download `ReelRecorder-Setup-x.y.z.exe`.
2. Run it. It installs for your user account only, so you won't get an admin prompt. It adds a Start-menu shortcut and, if you tick the box, a desktop shortcut.
3. Open **Reel Recorder** from the Start menu.

When a new version is released, the app offers to install it the next time it starts. It downloads the update, installs it in place and restarts itself. You can also press **App → Check now**.

## Settings panel

| Section | Options |
|---|---|
| **What to record** | Full screen (choose the monitor) · Active program (whichever app you were last using) · Specific window (pick from a list) |
| **Video format** | Normal size · Instagram Reel 9:16 only · Both at the same time · FPS 24/30/60 · Quality |
| **Reel camera** | Still zone (default: middle 30%) · Follow speed (calm ↔ snappy) |
| **On-screen extras** | Keyboard shortcuts on/off (corner, combos only) · Mouse clicks & scrolls on/off · Draw mouse pointer |
| **Preview** | Live preview window on/off (F10) |
| **Save videos to** | Pick any folder (default `Videos\Reel Recorder`) · Open folder |
| **App** | Hide the panel and preview from recordings · Minimise when recording starts · Hotkeys on/off · Auto-check for updates |

Settings are saved automatically to `%APPDATA%\ReelRecorder\settings.json`.

### Hotkeys
**F9** record/stop · **F11** pause/resume · **F10** preview on/off

### How the Reel camera follows you
The 9:16 frame holds still while the cursor stays inside the middle strip (30% by default). When the cursor leaves that strip, the camera glides over until the cursor is back in the centre, then stops. The motion is a critically damped spring with a speed limit, so it eases in and out with no jumps or overshoot. If you whip the mouse outside the frame, the camera speeds up to catch it.

### Active program / specific window
- **Active program**: click into the app you want, then press **F9**, or click back on the panel and press Record. The panel always records the last *other* app you used. The window is locked when recording starts.
- **Specific window**: open the dropdown to list the open windows. If you restart, the app finds the window again by its title or program.
- Window recording captures the window's area of the screen, so anything you drag on top of it will appear. If you resize the window while recording, the video keeps its size and the window is letter-boxed into it.

## Releasing a new version (for the maintainer)

```powershell
git tag v1.0.1
git push origin v1.0.1
```

GitHub Actions (`.github/workflows/release.yml`) builds the exe with PyInstaller, wraps it in an Inno Setup installer and publishes a GitHub Release. Every installed copy picks up the update.

## Run / build locally

```powershell
run.bat          # run from source (creates .venv on first run)
build.bat        # build dist\installer\ReelRecorder-Setup-<version>.exe (needs Inno Setup 6)
python src\main.py --mode both --source active   # headless command-line mode
```

## Project layout

```
src/app.py        settings panel (Tkinter) + hotkeys + updater UI
src/recorder.py   capture → render → ffmpeg engine (runs in a background thread)
src/camera.py     Reel 9:16 cursor-follow camera
src/capture.py    dxcam (fast) / mss screen + window-region capture
src/overlay.py    cursor, click/scroll ripples, keystroke chips
src/winutil.py    Win32 helpers: active window, window list, hide-from-capture
src/updater.py    GitHub Releases self-update
installer/        Inno Setup script + exe version info
```

## Notes
- ffmpeg is bundled (via `imageio-ffmpeg`), so there is nothing extra to install.
- Hiding the panel from recordings needs Windows 10 version 2004 or later.
- If shortcuts don't appear while an elevated (admin) app is focused, run Reel Recorder as administrator.
- Logs: `%APPDATA%\ReelRecorder\log.txt`.

MIT licensed.
