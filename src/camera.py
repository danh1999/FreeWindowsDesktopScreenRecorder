"""The 'camera' that decides which 9:16 slice of the source to show in a Reel.

Behaviour (per axis):
  * While the cursor stays inside the centre zone (default: the middle 30% of
    the frame) the camera holds perfectly still.
  * As soon as the cursor leaves that zone the camera "engages" and glides
    until the cursor is back in the middle, then disengages again.
  * Motion uses a critically-damped spring (no overshoot, no wobble) with a
    speed cap, so it eases in and out instead of jumping. If the cursor gets
    outside the visible frame entirely the speed cap is raised so the camera
    catches up quickly and the action is not missed.
  * The cursor's recent velocity is used to lead the target slightly, so fast
    sweeps across the screen are followed instead of lagging behind.
"""

from __future__ import annotations

import math
from typing import Tuple

from config import Config


class _Axis:
    def __init__(self, center: float):
        self.pos = center
        self.vel = 0.0
        self.engaged = False
        self.prev_cursor: float | None = None
        self.cursor_vel = 0.0

    def step(self, cursor: float, span: float, cfg: Config, dt: float) -> None:
        # Smoothed cursor velocity (px/s) for a little look-ahead.
        if self.prev_cursor is not None and dt > 0:
            inst = (cursor - self.prev_cursor) / dt
            self.cursor_vel += (inst - self.cursor_vel) * 0.25
        self.prev_cursor = cursor

        half_zone = max(0.0, min(0.9, cfg.reel_center_zone)) * span / 2.0
        settle = max(span * 0.03, 4.0)
        offset = cursor - self.pos

        if not self.engaged and abs(offset) > half_zone:
            self.engaged = True
        elif self.engaged and abs(offset) < settle and abs(self.vel) < span * 0.15:
            self.engaged = False

        if self.engaged:
            lead = max(-span * 0.15, min(span * 0.15, self.cursor_vel * 0.12))
            target = cursor + lead
        else:
            target = self.pos

        # Critically damped spring toward the target.
        omega = 2.0 * math.pi * max(0.2, cfg.reel_follow_speed)
        accel = omega * omega * (target - self.pos) - 2.0 * omega * self.vel
        self.vel += accel * dt

        outside = abs(offset) > span / 2.0
        vmax = span * (6.0 if outside else 2.2)
        self.vel = max(-vmax, min(vmax, self.vel))
        if not self.engaged:
            # Bleed off any residual drift so the frame settles completely.
            self.vel *= 0.80
            if abs(self.vel) < 0.5:
                self.vel = 0.0
        self.pos += self.vel * dt


class Camera:
    def __init__(self, cfg: Config, src_w: int, src_h: int):
        self.cfg = cfg
        self.src_w = self.src_h = 0
        self.crop_w = self.crop_h = 0
        self.x = _Axis(src_w / 2.0)
        self.y = _Axis(src_h / 2.0)
        self.set_source_size(src_w, src_h)

    def set_source_size(self, src_w: int, src_h: int) -> None:
        """(Re)compute the largest 9:16 crop that fits inside the source."""
        if (src_w, src_h) == (self.src_w, self.src_h):
            return
        self.src_w, self.src_h = max(2, src_w), max(2, src_h)
        self.crop_w, self.crop_h = self.cfg.crop_size(self.src_w, self.src_h)
        self._clamp()

    def _clamp(self) -> None:
        hw, hh = self.crop_w / 2.0, self.crop_h / 2.0
        for axis, lo, hi in ((self.x, hw, self.src_w - hw), (self.y, hh, self.src_h - hh)):
            if axis.pos < lo:
                axis.pos, axis.vel = lo, max(0.0, axis.vel)
            elif axis.pos > hi:
                axis.pos, axis.vel = hi, min(0.0, axis.vel)

    def update(self, cursor_x: float, cursor_y: float) -> Tuple[int, int, int, int]:
        """Advance one frame and return the crop rect (x0, y0, x1, y1) in source px."""
        dt = 1.0 / max(1, self.cfg.fps)
        self.x.step(cursor_x, self.crop_w, self.cfg, dt)
        if self.crop_h < self.src_h:
            self.y.step(cursor_y, self.crop_h, self.cfg, dt)
        else:
            self.y.pos = self.src_h / 2.0
        self._clamp()
        x0 = int(round(self.x.pos - self.crop_w / 2.0))
        y0 = int(round(self.y.pos - self.crop_h / 2.0))
        x0 = max(0, min(self.src_w - self.crop_w, x0))
        y0 = max(0, min(self.src_h - self.crop_h, y0))
        return x0, y0, x0 + self.crop_w, y0 + self.crop_h
