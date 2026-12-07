# PyInstaller spec - builds dist/ReelRecorder/ReelRecorder.exe (windowed, one-folder)
# Build:  pyinstaller --noconfirm ReelRecorder.spec
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for pkg in ("imageio_ffmpeg", "dxcam", "comtypes", "mss"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

hiddenimports += [
    "pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32",
    "win32api", "win32con", "win32gui",
]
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
    icon="assets/icon.ico",
    console=False,
    version="installer/version_info.txt",
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ReelRecorder", upx=False)
