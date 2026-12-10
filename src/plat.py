"""Pick the platform helpers: winutil on Windows, macutil on macOS.

Both expose the same functions (list_windows, window_rect, ForegroundTracker,
set_exclude_from_capture, ...), so the rest of the app is platform-neutral.
"""

import sys

if sys.platform == "darwin":
    from macutil import *  # noqa: F401,F403
else:
    from winutil import *  # noqa: F401,F403

IS_MAC = sys.platform == "darwin"
