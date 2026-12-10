# Third-party components

Reel Recorder bundles these open-source components. Each stays under its own
licence, which applies to that component only.

| Component | Used for | Licence | Source |
|---|---|---|---|
| Python | runtime | PSF License | https://www.python.org |
| FFmpeg (via imageio-ffmpeg) | video encoding, audio mixing (run as a separate program) | GPL-3.0 build | https://ffmpeg.org · https://github.com/imageio/imageio-binaries |
| imageio-ffmpeg | locating FFmpeg | BSD-2-Clause | https://github.com/imageio/imageio-ffmpeg |
| OpenCV (opencv-python) | image processing | Apache-2.0 | https://github.com/opencv/opencv-python |
| NumPy | arrays | BSD-3-Clause | https://numpy.org |
| mss | screen capture | MIT | https://github.com/BoboTiG/python-mss |
| DXcam | fast screen capture (Windows) | MIT | https://github.com/ra1nty/DXcam |
| pynput | hotkeys, keystroke and click display | LGPL-3.0 | https://github.com/moses-palmer/pynput |
| CustomTkinter | user interface | MIT | https://github.com/TomSchimansky/CustomTkinter |
| Pillow | preview images | MIT-CMU (HPND) | https://python-pillow.org |
| SoundCard | microphone / computer sound | BSD-3-Clause | https://github.com/bastibe/SoundCard |
| pywin32 | Windows APIs | PSF License | https://github.com/mhammond/pywin32 |
| PyObjC | macOS APIs | MIT | https://github.com/ronaldoussoren/pyobjc |

The FFmpeg program is shipped unmodified as a separate executable. Its complete
source code is available from the links above.
