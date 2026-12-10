"""macOS versions of the window helpers (Quartz window list).

Window ids are CoreGraphics window numbers. Coordinates are screen points
with the origin at the top-left of the main display, the same space mss and
pynput use. Retina scaling is handled by the recorder (pixels / points).

Permissions macOS will ask for the first time:
  * Screen Recording  - to capture the screen and read window titles
  * Accessibility / Input Monitoring - for hotkeys, keystrokes and clicks
  * Microphone        - only if mic recording is switched on
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

OWN_PID = os.getpid()
IS_WIN = False

try:
    import Quartz  # pyobjc-framework-Quartz
except Exception:  # noqa: BLE001  (lets the module import on other platforms for tests)
    Quartz = None

_SKIP_OWNERS = {"Window Server", "Dock", "Control Centre", "Control Center", "Notification Centre",
                "Notification Center", "SystemUIServer", "Spotlight", "WindowManager"}


def set_dpi_aware() -> None:
    pass  # macOS reports points; the recorder converts with the pixel scale


def _window_infos(on_screen_only: bool = True) -> List[Dict]:
    if Quartz is None:
        return []
    opts = Quartz.kCGWindowListExcludeDesktopElements
    if on_screen_only:
        opts |= Quartz.kCGWindowListOptionOnScreenOnly
    infos = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
    return [dict(i) for i in infos]


def _info(wid: int) -> Optional[Dict]:
    if Quartz is None or not wid:
        return None
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, wid) or []
    for i in infos:
        if int(i.get("kCGWindowNumber", 0)) == wid:
            return dict(i)
    return None


def _usable(i: Dict) -> bool:
    if int(i.get("kCGWindowLayer", 1)) != 0:
        return False
    if int(i.get("kCGWindowOwnerPID", 0)) == OWN_PID:
        return False
    if i.get("kCGWindowOwnerName", "") in _SKIP_OWNERS:
        return False
    # Invisible helper windows (often full-screen) are not something to record.
    if float(i.get("kCGWindowAlpha", 1)) < 0.05:
        return False
    b = i.get("kCGWindowBounds") or {}
    return float(b.get("Width", 0)) > 50 and float(b.get("Height", 0)) > 50


def window_pid(wid: int) -> int:
    i = _info(wid)
    return int(i.get("kCGWindowOwnerPID", 0)) if i else 0


def is_own(wid: int) -> bool:
    return window_pid(wid) == OWN_PID


def is_window(wid: Optional[int]) -> bool:
    return _info(wid or 0) is not None


def is_minimised(wid: int) -> bool:
    i = _info(wid)
    return bool(i) and not bool(i.get("kCGWindowIsOnscreen", False))


def window_title(wid: int) -> str:
    i = _info(wid) or {}
    return str(i.get("kCGWindowName") or i.get("kCGWindowOwnerName") or "")


def window_exe(wid: int) -> str:
    i = _info(wid) or {}
    return str(i.get("kCGWindowOwnerName") or "")


def list_windows() -> List[Tuple[int, str, str]]:
    out = []
    for i in _window_infos():
        if _usable(i):
            owner = str(i.get("kCGWindowOwnerName") or "")
            title = str(i.get("kCGWindowName") or owner)
            out.append((int(i["kCGWindowNumber"]), title, owner))
    return out


def find_window(title: str, exe: str) -> Optional[int]:
    wins = list_windows()
    for w, t, _ in wins:
        if title and t == title:
            return w
    for w, _, e in wins:
        if exe and e == exe:
            return w
    return None


def virtual_screen() -> Tuple[int, int, int, int]:
    try:
        import mss

        with mss.mss() as s:
            m = s.monitors[0]
            return m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]
    except Exception:  # noqa: BLE001
        return 0, 0, 10000, 10000


def window_rect(wid: int, clip: bool = True) -> Tuple[int, int, int, int]:
    i = _info(wid) or {}
    b = i.get("kCGWindowBounds") or {}
    l, t = int(b.get("X", 0)), int(b.get("Y", 0))
    r, bt = l + int(b.get("Width", 0)), t + int(b.get("Height", 0))
    if clip:
        vl, vt, vr, vb = virtual_screen()
        l, t, r, bt = max(l, vl), max(t, vt), min(r, vr), min(bt, vb)
    return l, t, r, bt


class ForegroundTracker:
    """Front-most normal window that isn't ours (window list is front-to-back)."""

    def __init__(self) -> None:
        self.last: Optional[int] = None

    def poll(self) -> Optional[int]:
        front = _frontmost_pid()
        if front == OWN_PID:
            return self.last  # our panel is in front: keep the previous app
        infos = _window_infos()
        if front:
            # The front app's own top window (list is front-to-back).
            for i in infos:
                if int(i.get("kCGWindowOwnerPID", 0)) == front and _usable(i):
                    self.last = int(i["kCGWindowNumber"])
                    return self.last
        for i in infos:
            if int(i.get("kCGWindowLayer", 1)) != 0:
                continue
            if int(i.get("kCGWindowOwnerPID", 0)) == OWN_PID:
                return self.last
            if _usable(i):
                self.last = int(i["kCGWindowNumber"])
                return self.last
        return self.last


def _frontmost_pid() -> int:
    try:
        import AppKit

        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else 0
    except Exception:  # noqa: BLE001
        return 0


def grab_window(wid: int):
    """The window's own picture (BGR), even where other windows cover it."""
    if Quartz is None:
        return None
    import numpy as np

    img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow,
                                         wid, Quartz.kCGWindowImageBoundsIgnoreFraming)
    if img is None:
        return None
    w, h = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
    if w < 2 or h < 2:
        return None
    bpr = Quartz.CGImageGetBytesPerRow(img)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    arr = np.frombuffer(bytes(data), np.uint8).reshape(h, bpr // 4, 4)[:, :w, :3]
    return np.ascontiguousarray(arr)


def screen_permission_ok() -> bool:
    try:
        f = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        return bool(f()) if f is not None else True
    except Exception:  # noqa: BLE001
        return True


def set_exclude_from_capture(_hwnd: int, exclude: bool) -> bool:
    """Hide all of this app's windows from screen capture (main thread only)."""
    try:
        import AppKit

        for w in AppKit.NSApp.windows():
            w.setSharingType_(0 if exclude else 1)  # NSWindowSharingNone / ReadOnly
        return True
    except Exception:  # noqa: BLE001
        return False


def find_own_window(_title: str) -> int:
    return 0
