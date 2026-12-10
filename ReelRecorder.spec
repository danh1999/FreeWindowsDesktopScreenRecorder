# PyInstaller spec for Windows (dist/ReelRecorder/ReelRecorder.exe)
# and macOS (dist/Reel Recorder.app).   Build: pyinstaller --noconfirm ReelRecorder.spec
import re
import sys
from PyInstaller.utils.hooks import collect_all

IS_MAC = sys.platform == "darwin"
VERSION = re.search(r'"(.+)"', open("src/version.py", encoding="utf-8").read()).group(1)

pkgs = ["imageio_ffmpeg", "mss", "customtkinter", "soundcard"]
pkgs += ["Quartz", "AppKit"] if IS_MAC else ["dxcam", "comtypes"]
datas, binaries, hiddenimports = [], [], []
for pkg in pkgs:
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

if IS_MAC:
    hiddenimports += ["pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput._util.darwin", "macutil"]
else:
    hiddenimports += ["pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32",
                      "win32api", "win32con", "win32gui", "winutil"]
hiddenimports += ["selftest", "PIL._tkinter_finder"]
datas += [("assets/icon.ico", "assets"), ("assets/icon.png", "assets")]

a = Analysis(
    ["src/app.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["matplotlib", "PyQt5", "PySide6", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ReelRecorder",
    icon="assets/icon.icns" if IS_MAC else "assets/icon.ico",
    console=False,
    version=None if IS_MAC else "installer/version_info.txt",
    upx=False,
    argv_emulation=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ReelRecorder", upx=False)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="Reel Recorder.app",
        icon="assets/icon.icns",
        bundle_identifier="io.github.danh1999.reelrecorder",
        version=VERSION,
        info_plist={
            "CFBundleName": "Reel Recorder",
            "CFBundleDisplayName": "Reel Recorder",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": "Reel Recorder records your microphone when you switch on Microphone.",
            "NSAppleEventsUsageDescription": "Reel Recorder needs this to show which app is active.",
        },
    )
