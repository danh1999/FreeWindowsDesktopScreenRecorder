"""Small Win32 helpers (ctypes only, so nothing extra to install).

- DPI awareness so window rectangles match screen pixels
- tracking the last foreground window that isn't this app ("active program")
- listing top-level windows for the "specific window" picker
- excluding our own windows (panel + preview) from screen capture
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from typing import List, Optional, Tuple

IS_WIN = sys.platform == "win32"

if IS_WIN:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        dwmapi = ctypes.windll.dwmapi
    except OSError:  # pragma: no cover
        dwmapi = None
    # 64-bit safe return types for handle-returning calls.
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindow.restype = wintypes.HWND
    user32.FindWindowW.restype = wintypes.HWND
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]

OWN_PID = os.getpid()
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14


def set_dpi_aware() -> None:
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:  # noqa: BLE001
        try:
            user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def is_own(hwnd: int) -> bool:
    return bool(hwnd) and window_pid(hwnd) == OWN_PID


def is_window(hwnd: Optional[int]) -> bool:
    return bool(hwnd) and IS_WIN and bool(user32.IsWindow(wintypes.HWND(hwnd)))


def is_minimised(hwnd: int) -> bool:
    return bool(user32.IsIconic(wintypes.HWND(hwnd)))


def window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 1)
    return buf.value


def window_exe(hwnd: int) -> str:
    pid = window_pid(hwnd)
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def _is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    val = wintypes.DWORD()
    res = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)
    )
    return res == 0 and val.value != 0


def _is_capturable(hwnd: int) -> bool:
    if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
        return False
    if user32.GetWindow(wintypes.HWND(hwnd), 4):  # GW_OWNER -> skip owned popups
        return False
    ex_style = user32.GetWindowLongW(wintypes.HWND(hwnd), -20)
    if ex_style & 0x80:  # WS_EX_TOOLWINDOW
        return False
    if _is_cloaked(hwnd) or not window_title(hwnd).strip():
        return False
    l, t, r, b = window_rect(hwnd, clip=False)
    return (r - l) > 50 and (b - t) > 50


def list_windows() -> List[Tuple[int, str, str]]:
    """Return [(hwnd, title, exe)] of normal top-level windows not owned by us."""
    if not IS_WIN:
        return []
    out: List[Tuple[int, str, str]] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        h = int(hwnd or 0)
        try:
            if h and not is_own(h) and _is_capturable(h):
                out.append((h, window_title(h), window_exe(h)))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(proto(cb), 0)
    return out


def find_window(title: str, exe: str) -> Optional[int]:
    wins = list_windows()
    for h, t, _ in wins:
        if title and t == title:
            return h
    for h, _, e in wins:
        if exe and e.lower() == exe.lower():
            return h
    return None


def virtual_screen() -> Tuple[int, int, int, int]:
    x = user32.GetSystemMetrics(76)
    y = user32.GetSystemMetrics(77)
    w = user32.GetSystemMetrics(78)
    h = user32.GetSystemMetrics(79)
    return x, y, x + w, y + h


def window_rect(hwnd: int, clip: bool = True) -> Tuple[int, int, int, int]:
    """Visible window bounds (no invisible resize border), in screen pixels."""
    rect = wintypes.RECT()
    ok = False
    if dwmapi is not None:
        ok = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        ) == 0
    if not ok:
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    l, t, r, b = rect.left, rect.top, rect.right, rect.bottom
    if clip:
        vl, vt, vr, vb = virtual_screen()
        l, t, r, b = max(l, vl), max(t, vt), min(r, vr), min(b, vb)
    return l, t, r, b


class ForegroundTracker:
    """Remembers the last foreground window that belongs to another program."""

    def __init__(self) -> None:
        self.last: Optional[int] = None

    def poll(self) -> Optional[int]:
        if not IS_WIN:
            return None
        fg = int(user32.GetForegroundWindow() or 0)
        if fg and not is_own(fg):
            # Desktop / taskbar count as "nothing in particular".
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wintypes.HWND(fg), cls, 64)
            if cls.value not in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                if _is_capturable(fg):
                    self.last = fg
        if self.last is not None and not is_window(self.last):
            self.last = None
        return self.last


def set_exclude_from_capture(hwnd: int, exclude: bool) -> bool:
    """Hide a window of ours from screen recordings (Windows 10 2004+)."""
    if not IS_WIN or not hwnd:
        return False
    try:
        return bool(user32.SetWindowDisplayAffinity(
            wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        ))
    except Exception:  # noqa: BLE001
        return False


def find_own_window(title: str) -> int:
    if not IS_WIN:
        return 0
    return int(user32.FindWindowW(None, title) or 0)


def grab_window(_hwnd: int):
    return None  # Windows: the recorder captures the window's area of the screen


def screen_permission_ok() -> bool:
    return True
