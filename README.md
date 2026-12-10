<p align="center"><img src="assets/icon.png" width="128" alt="Reel Recorder icon"></p>

# Reel Recorder: free desktop screen recorder for Windows and Mac

A screen recorder with a clean dark panel. It records your **full screen**, **just one app** (Chrome, Photoshop…) or a **window you pick**. Choose **normal size**, a **vertical 1080×1920 Instagram Reel** that follows your mouse, or **both at once**. It can also record your **microphone** and the **computer's sound**, and show your **keyboard shortcuts and mouse clicks** on screen. Installed copies **update themselves**.

## Install

Go to **[Releases](https://github.com/danh1999/FreeWindowsDesktopScreenRecorder/releases)**, then:

| | Download | Notes |
|---|---|---|
| **Windows 10 / 11** (64-bit) | `ReelRecorder-Setup-x.y.z.exe` | Installs for your user account only, so there's no admin prompt. Updates install themselves and the app restarts. |
| **Mac** (Apple Silicon, macOS 11+) | `ReelRecorder-mac-x.y.z.dmg` | Open it and drag **Reel Recorder** into Applications. The app isn't signed yet, so the first time macOS blocks it. Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. On macOS 14 and earlier you can instead right-click the app and choose **Open**. |

Every release is built automatically, installed and self-tested on **Windows 10 (21H2 core)**, **Windows 11 (24H2 core)** and **macOS** before it's published.

## Using it

- **Record:** press the red button or **F9**. **F11** pauses and resumes. **F10** shows or hides the preview.
- **While recording:** the panel shrinks to a small floating bar with the timer, Pause and Stop buttons. You can drag the bar anywhere. Turn this off under ⚙.
- Files save to `Videos\Reel Recorder` (Mac: `Movies/Reel Recorder`), or to any folder you choose.

### Settings
| Section | Options |
|---|---|
| **What to record** | Full screen (choose the monitor) · Active app (the last app you clicked into) · Pick window |
| **Video format** | Normal · Reel only (9:16) · Both at once · 24/30/60 FPS · Quality |
| **Reel camera** | Still zone (default: middle 22%) · Follow speed |
| **Audio** | Microphone (pick your headset or USB mic) · Computer sound |
| **On screen** | Keyboard shortcuts (corner; option to show combos only) · Mouse clicks & scrolls · Mouse pointer · Live preview |
| **⚙ App** | Hide the panel from recordings · Mini bar while recording · Hotkeys · Auto-update · Encoder (GPU or CPU) |

### Good to know
- **Recordings always play at real speed.** If your PC can't capture every frame, the recorder repeats the last frame rather than speeding the video up. The status line tells you when that's happening (for example "capturing 18 fps"). To fix it, choose 24 FPS or record a smaller area.
- **Graphics-card encoding:** NVIDIA, Intel and AMD encoders on Windows, and VideoToolbox on Mac, are used automatically when available. They're much faster than CPU encoding.
- **Reel camera:** the frame stays still while your mouse is inside the still zone. Once the mouse leaves it, the frame glides smoothly until the mouse is centred again.
- **Keyboard shortcuts** stay on screen for about 3 seconds. New ones appear at the bottom and push older ones up, and older ones dim. At most 4 show at once, and repeats show as `Ctrl + Z  x3`.
- **Computer sound on Windows** records whatever you hear through your current output, speakers or headphones. With headphones, your mic won't pick up the computer's sound.
- **Computer sound on Mac** needs the free [BlackHole](https://existential.audio/blackhole/) driver. Set up a Multi-Output Device so you can still hear the sound, then choose BlackHole in the panel.
- **Mac permissions:** the first time, macOS asks for **Screen Recording**, **Accessibility/Input Monitoring** (for hotkeys and on-screen keys) and **Microphone**. Grant them, then reopen the app.
- **Windows:** hiding the panel from recordings needs Windows 10 version 2004 (May 2020) or later, which includes every Windows 11. On older versions the panel can simply appear in recordings.
- **Recording a window** captures that window's area of the screen, so anything you drag on top of it will appear too.

## Releasing a new version (maintainer)

Double-click **release.bat**. It reads the version from `src/version.py`, or you can pass one: `release.bat 1.2.0`. It commits, pushes and tags the release. GitHub Actions (`.github/workflows/release.yml`) then builds, tests and publishes it in about 10 minutes.

## Run / build locally

```powershell
run.bat          # run from source (creates .venv on first run)
build.bat        # Windows installer -> dist\installer\ (needs Inno Setup 6)
ReelRecorder.exe --selftest    # check an installed copy; results in %APPDATA%\ReelRecorder\selftest.txt
```

## Project layout

```
src/app.py        panel, mini bar, preview (customtkinter)
src/recorder.py   capture → render → encode engine, real-time pacing, audio mixing
src/audio.py      microphone + computer-sound capture (soundcard)
src/camera.py     Reel 9:16 cursor-follow camera
src/overlay.py    cursor, click/scroll ripples, stacked keystroke chips
src/capture.py    dxcam / mss screen and window capture
src/winutil.py    Windows helpers · src/macutil.py  Mac helpers (plat.py picks one)
src/updater.py    self-update from GitHub Releases
src/selftest.py   --selftest checks run by CI on every build
```

Free to use. © 2026 danh1999, all rights reserved: see [LICENSE](LICENSE) and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Logs: `%APPDATA%\ReelRecorder\log.txt` (Mac: `~/Library/Application Support/ReelRecorder/log.txt`).
