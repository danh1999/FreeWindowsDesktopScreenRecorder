"""Keyboard / mouse hooks: pynput on Windows, our own Quartz event tap on macOS.

pynput's macOS keyboard listener asks the system for the keyboard layout
(TIS/TSM calls) from a background thread. Recent macOS versions abort the app
for that ("trace trap"), so on a Mac we listen with a CoreGraphics event tap
instead, which is safe off the main thread, and read characters straight from
each event. Only the small part of the pynput API this app uses is provided:

    keyboard.Key.<name>, keyboard.Listener(on_press=, on_release=)
    mouse.Listener(on_click=, on_scroll=), mouse.Controller().position

Key objects carry .name (special keys, e.g. "f9", "space", "ctrl_l"), .char
(typed character) and .vk (Windows-style code for letters/digits: ord("A")...).
"""

from __future__ import annotations

import sys
import threading
import time
from types import SimpleNamespace
from typing import Callable, List, Optional

IS_MAC = sys.platform == "darwin"

if not IS_MAC:
    from pynput import keyboard, mouse  # noqa: F401

    def permission_problems() -> List[str]:
        return []

    def request_permissions() -> None:
        pass

else:
    import Quartz  # pyobjc-framework-Quartz

    # ---------------------------------------------------------------- keys
    class _Key:
        __slots__ = ("name", "char", "vk")

        def __init__(self, name: Optional[str] = None, char: Optional[str] = None, vk: Optional[int] = None):
            self.name, self.char, self.vk = name, char, vk

        def __eq__(self, other):
            return isinstance(other, _Key) and self.name is not None and self.name == other.name

        def __hash__(self):
            return hash(self.name) if self.name is not None else id(self)

        def __repr__(self):
            return f"Key({self.name or self.char!r})"

    _MOD_NAMES = ["ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r", "alt_gr", "shift", "shift_l",
                  "shift_r", "cmd", "cmd_l", "cmd_r"]
    Key = SimpleNamespace(**{n: _Key(n) for n in _MOD_NAMES})

    # macOS virtual key codes
    _MODS = {  # keycode: (key, flag mask)
        55: (Key.cmd_l, 1 << 20), 54: (Key.cmd_r, 1 << 20),
        56: (Key.shift_l, 1 << 17), 60: (Key.shift_r, 1 << 17),
        58: (Key.alt_l, 1 << 19), 61: (Key.alt_r, 1 << 19),
        59: (Key.ctrl_l, 1 << 18), 62: (Key.ctrl_r, 1 << 18),
    }
    _SPECIAL = {
        36: "enter", 76: "enter", 48: "tab", 49: "space", 51: "backspace", 53: "esc", 117: "delete",
        123: "left", 124: "right", 125: "down", 126: "up", 115: "home", 119: "end",
        116: "page_up", 121: "page_down", 57: "caps_lock",
        122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6", 98: "f7", 100: "f8",
        101: "f9", 109: "f10", 103: "f11", 111: "f12", 105: "f13", 107: "f14", 113: "f15",
    }
    # ANSI layout: letters/digits by key position, used when Option/Ctrl change the character.
    _US = {
        0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v", 11: "b",
        12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t", 18: "1", 19: "2", 20: "3", 21: "4",
        22: "6", 23: "5", 24: "=", 25: "9", 26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "o",
        32: "u", 33: "[", 34: "i", 35: "p", 37: "l", 38: "j", 39: "'", 40: "k", 41: ";", 42: "\\",
        43: ",", 44: "/", 45: "n", 46: "m", 47: ".", 50: "`",
    }
    _ALT_CTRL = (1 << 19) | (1 << 18)

    def _key_from_event(event, keycode: int, flags: int) -> _Key:
        if keycode in _SPECIAL:
            return _Key(_SPECIAL[keycode])
        base = _US.get(keycode)
        vk = ord(base.upper()) if base and base.isalnum() else None
        char = None
        if not (flags & _ALT_CTRL):
            try:
                n, s = Quartz.CGEventKeyboardGetUnicodeString(event, 4, None, None)
                char = s[:n] if s else None
            except Exception:  # noqa: BLE001
                char = None
        if not char:
            char = base
        return _Key(None, char, vk)

    # ---------------------------------------------------------------- tap
    class _Tap:
        """One shared event tap thread; listeners subscribe to it."""

        def __init__(self) -> None:
            self.subs: List[object] = []
            self.lock = threading.Lock()
            self.thread: Optional[threading.Thread] = None
            self.ok = False
            self.failed = False
            self._tap = None
            self._mods_down = set()

        def add(self, sub) -> None:
            with self.lock:
                self.subs.append(sub)
                if self.thread is None:
                    self.thread = threading.Thread(target=self._run, daemon=True, name="event-tap")
                    self.thread.start()

        def remove(self, sub) -> None:
            with self.lock:
                if sub in self.subs:
                    self.subs.remove(sub)

        def _emit(self, kind: str, *args) -> None:
            with self.lock:
                subs = list(self.subs)
            for s in subs:
                fn = getattr(s, kind, None)
                if fn is not None:
                    try:
                        fn(*args)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[input] {kind} handler error: {exc}")

        def _callback(self, proxy, etype, event, refcon):
            try:
                if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                    if self._tap is not None:
                        Quartz.CGEventTapEnable(self._tap, True)
                    return event
                if etype in (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp):
                    code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                    flags = Quartz.CGEventGetFlags(event)
                    key = _key_from_event(event, code, flags)
                    self._emit("_press" if etype == Quartz.kCGEventKeyDown else "_release", key)
                elif etype == Quartz.kCGEventFlagsChanged:
                    code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                    if code in _MODS:
                        key, mask = _MODS[code]
                        down = bool(Quartz.CGEventGetFlags(event) & mask)
                        if down and code not in self._mods_down:
                            self._mods_down.add(code)
                            self._emit("_press", key)
                        elif not down and code in self._mods_down:
                            self._mods_down.discard(code)
                            self._emit("_release", key)
                elif etype in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventRightMouseDown,
                               Quartz.kCGEventOtherMouseDown):
                    p = Quartz.CGEventGetLocation(event)
                    name = {Quartz.kCGEventLeftMouseDown: "left",
                            Quartz.kCGEventRightMouseDown: "right"}.get(etype, "middle")
                    self._emit("_click", p.x, p.y, SimpleNamespace(name=name), True)
                elif etype == Quartz.kCGEventScrollWheel:
                    p = Quartz.CGEventGetLocation(event)
                    dy = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis1)
                    dx = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis2)
                    if dy or dx:
                        self._emit("_scroll", p.x, p.y, int(dx), int(dy))
            except Exception as exc:  # noqa: BLE001
                print(f"[input] tap error: {exc}")
            return event

        def _run(self) -> None:
            bit = Quartz.CGEventMaskBit
            mask = (bit(Quartz.kCGEventKeyDown) | bit(Quartz.kCGEventKeyUp) | bit(Quartz.kCGEventFlagsChanged)
                    | bit(Quartz.kCGEventLeftMouseDown) | bit(Quartz.kCGEventRightMouseDown)
                    | bit(Quartz.kCGEventOtherMouseDown) | bit(Quartz.kCGEventScrollWheel))
            # Without Input Monitoring permission the tap can't be made yet:
            # keep trying, so it starts working as soon as it is allowed.
            while True:
                tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                              Quartz.kCGEventTapOptionListenOnly, mask, _cb, None)
                if tap is not None:
                    break
                if not self.failed:
                    print("[input] keyboard/mouse monitoring not allowed yet (Input Monitoring permission)")
                self.failed = True
                time.sleep(3)
            self._tap = tap
            self.ok, self.failed = True, False
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(loop, src, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            print("[input] event tap running")
            Quartz.CFRunLoopRun()

    _tap = _Tap()

    def _cb(proxy, etype, event, refcon):  # plain function: what PyObjC expects for a C callback
        return _tap._callback(proxy, etype, event, refcon)

    class _KeyboardListener:
        def __init__(self, on_press: Optional[Callable] = None, on_release: Optional[Callable] = None):
            self._on_press, self._on_release = on_press, on_release
            self.daemon = True

        def _press(self, key):
            if self._on_press:
                self._on_press(key)

        def _release(self, key):
            if self._on_release:
                self._on_release(key)

        def start(self):
            _tap.add(self)

        def stop(self):
            _tap.remove(self)

    class _MouseListener:
        def __init__(self, on_click: Optional[Callable] = None, on_scroll: Optional[Callable] = None):
            self._on_click, self._on_scroll = on_click, on_scroll
            self.daemon = True

        def _click(self, *a):
            if self._on_click:
                self._on_click(*a)

        def _scroll(self, *a):
            if self._on_scroll:
                self._on_scroll(*a)

        def start(self):
            _tap.add(self)

        def stop(self):
            _tap.remove(self)

    class _Controller:
        @property
        def position(self):
            p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            return (p.x, p.y)

    keyboard = SimpleNamespace(Key=Key, Listener=_KeyboardListener)
    mouse = SimpleNamespace(Listener=_MouseListener, Controller=_Controller)

    # ---------------------------------------------------------- permissions
    def permission_problems() -> List[str]:
        """Plain-English list of macOS permissions still missing."""
        out = []
        try:
            if hasattr(Quartz, "CGPreflightScreenCaptureAccess") and not Quartz.CGPreflightScreenCaptureAccess():
                out.append("Screen Recording")
        except Exception:  # noqa: BLE001
            pass
        try:
            if hasattr(Quartz, "CGPreflightListenEventAccess") and not Quartz.CGPreflightListenEventAccess():
                out.append("Input Monitoring")
        except Exception:  # noqa: BLE001
            pass
        return out

    def request_permissions() -> None:
        """Ask macOS to show its permission prompts (main thread)."""
        for fn in ("CGRequestScreenCaptureAccess", "CGRequestListenEventAccess"):
            try:
                f = getattr(Quartz, fn, None)
                if f is not None:
                    f()
            except Exception:  # noqa: BLE001
                pass
