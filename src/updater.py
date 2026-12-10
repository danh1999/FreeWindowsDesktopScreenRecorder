"""Self-update from GitHub Releases.

The release workflow uploads ReelRecorder-Setup-<version>.exe to each GitHub
Release. On start-up (and from "Check now") the app asks the GitHub API for the
latest release; if it is newer it downloads the installer and runs it silently.
The installer closes the running app, upgrades it in place and relaunches it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

from version import __version__

REPO = "danh1999/FreeWindowsDesktopScreenRecorder"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"


@dataclass
class Release:
    version: str
    url: str           # installer download URL ("" if none attached)
    page: str
    notes: str


def _parse(v: str):
    nums = [int(n) for n in re.findall(r"\d+", v)[:4]]
    return tuple(nums + [0] * (4 - len(nums)))


def is_newer(latest: str, current: str = __version__) -> bool:
    return _parse(latest) > _parse(current)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def fetch_latest(timeout: float = 8.0) -> Optional[Release]:
    req = urllib.request.Request(API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ReelRecorder/{__version__}",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:  # no releases published yet
            return None
        raise
    tag = data.get("tag_name") or ""
    url = ""
    want_mac = sys.platform == "darwin"
    for asset in data.get("assets", []):
        name = asset.get("name", "").lower()
        if (want_mac and name.endswith(".dmg")) or (
                not want_mac and name.endswith(".exe") and "setup" in name):
            url = asset.get("browser_download_url", "")
            break
    return Release(tag.lstrip("vV"), url, data.get("html_url") or RELEASES_PAGE,
                   (data.get("body") or "").strip())


def download(url: str, progress: Optional[Callable[[float], None]] = None) -> str:
    dest = os.path.join(tempfile.gettempdir(), os.path.basename(url.split("?")[0]))
    req = urllib.request.Request(url, headers={"User-Agent": f"ReelRecorder/{__version__}"})
    with urllib.request.urlopen(req, timeout=30) as resp, open(dest + ".part", "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)
    os.replace(dest + ".part", dest)
    return dest


def run_installer(path: str) -> None:
    """Start the installer detached; the caller should then exit the app.

    macOS: opens the downloaded .dmg; drag Reel Recorder into Applications.
    """
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
        return
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
        creationflags=flags, close_fds=True,
    )
