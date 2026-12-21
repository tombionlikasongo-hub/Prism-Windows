"""Artwork, touch pose and three-facet orbit shared by the Prism surfaces."""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent.parent / "assets"


@lru_cache(maxsize=7)
def artwork(name):
    with Image.open(ASSETS / (name + ".png")) as asset:
        return asset.convert("RGBA")


@dataclass(frozen=True)
class Pose:
    pull: float = 0
    angle: float = 0
    x: float = 0
    y: float = 0


class Flight:
    """Sample interrupted or re-entered gestures from the last visible pose."""

    def __init__(self):
        self.inside = False
        self.start = self.pointer_time = 0.0
        self.origin = Pose()
        self.target = self.previous = (0.0, 0.0)

    def track(self, now, point):
        entering = point is not None
        current = self.pose(now)
        if entering:
            self.previous = current.x, current.y
            self.target = tuple(min(1, max(-1, v)) for v in point)
            self.pointer_time = now
        if entering != self.inside:
            self.origin, self.inside, self.start = current, entering, now

    def pose(self, now):
        p = self.origin
        t = max(0.0, now - self.start)
        if self.inside:
            q = min(1.0, t / 0.37)
            separation = 1 - (1 - q)**3 * (1 + 1.25*q)
            bloom = q*q*(3 - 2*q)
            steer = 1 - (1 - min(1, max(0, (now - self.pointer_time)/0.11)))**2
            x, y = (a + (b-a)*steer for a, b in zip(self.previous, self.target))
            return Pose(p.pull + (1-p.pull)*separation, p.angle + 1.53*t + 0.36*(1-p.pull)*bloom, x, y)
        if t >= 0.31:
            return Pose()
        q = t / 0.31
        fade = 1 - q*q*(3 - 2*q)
        return Pose(p.pull*fade, (math.remainder(p.angle, math.tau) + 1.53*t)*fade, p.x, p.y)

    def sample(self, now, inside):
        if inside != self.inside:
            self.track(now, (0, 0) if inside else None)
        p = self.pose(now)
        return p.pull, p.angle


@lru_cache(maxsize=64)
def _tile(asset, side):
    return artwork(asset).resize((side, side), Image.Resampling.LANCZOS)


@lru_cache(maxsize=2)
def _glow(blue):
    # Transparent at the edge, including the outermost pixel at every scale.
    # Pillow measures radius to the corners. Remap to the inscribed ellipse.
    radial = Image.radial_gradient("L").point(lambda v: min(255, v*math.sqrt(2)))
    palette = ([(0, (73,236,255,242)), (97, (6,158,255,168)), (161, (2,109,255,61)),
                (214, (22,58,255,10)), (250, (22,58,255,0))] if blue else
               [(0, (180,252,255,255)), (69, (53,223,255,245)), (125, (0,141,255,194)),
                (181, (23,90,255,84)), (250, (37,71,255,0))])
    rgba = [tuple(round(x+(y-x)*(i-a)/(b-a)) for x, y in zip(start, end))
            for (a, start), (b, end) in pairwise(palette) for i in range(a, b)]
    rgba.extend([palette[-1][1]] * (256-len(rgba)))
    return Image.merge("RGBA", tuple(radial.point(list(channel)) for channel in zip(*rgba)))


@lru_cache(maxsize=96)
def _pool(width, height, blue):
    return _glow(blue).resize((width, height), Image.Resampling.BILINEAR)


def pool(image, scale, x, y, rx, ry, power, blue=False):
    if power <= .002 or min(rx, ry) <= 0:
        return
    w, h = max(1, round(2*rx*scale)), max(1, round(2*ry*scale))
    tile = _pool(w, h, blue).copy()
    tile.putalpha(tile.getchannel("A").point(lambda v: v*min(1, power)))
    image.alpha_composite(tile, (round(x*scale-w/2), round(y*scale-h/2)))


def orbit(image, scale, pull, phase, awake=False, *, center=None, diameter=20.5, status=None):
    """Light streaks follow, rather than tracing, each moving facet."""
    cx, cy = center or (image.width/scale/2, image.height/scale/2)

    def stamp(asset, x, y, size, angle=0.0, opacity=1.0):
        tile = _tile(asset, max(1, round(size*scale)))
        if angle:
            tile = tile.rotate(-math.degrees(angle), Image.Resampling.BICUBIC, expand=True)
        if opacity < 1:
            tile = tile.copy()
            tile.putalpha(tile.getchannel("A").point(lambda v: v*opacity))
        image.alpha_composite(tile, (round(x*scale - tile.width/2), round(y*scale - tile.height/2)))

    if 0 < pull < 1:
        pool(image, scale, cx, cy, 4+25*pull, 4+14*pull, 3.4*pull*(1-pull))
    if pull < 0.6:
        stamp("lens", cx, cy, 7.8+14*pull*pull, opacity=(1-pull/0.6)**1.4)
    rest = diameter*.268
    rx, ry = rest+(33.2-rest)*pull, rest+(17.35-rest)*pull

    def location(angle):
        u, v = math.sin(angle), -math.cos(angle)
        return (cx+u*rx, cy+v*(ry+1.75*v*pull), math.atan2((ry+3.5*v*pull)*u, -rx*v), (1+v)/2)

    faces = []
    for i in range(3):
        angle = phase+i*math.tau/3
        x, y, tangent, depth = location(angle)
        trail = (pull-0.55)/0.45
        if trail > 0:
            for j in range(1, 6):
                t = j/5
                a, b, _, _ = location(angle-(.20+.40*t)*trail)
                pool(image, scale, a, b, 6, 4.9-2.7*t, trail*(.34-.31*t))
        pool(image, scale, x, y, 12, 9, pull*.49)
        faces.append((f"facet-{i}", x, y, diameter+(.5+5.6*depth)*pull, tangent))
    for face in faces:
        stamp(*face)
    if awake and not status:
        status = "#6df4da"
    if status:
        dot(image, scale, cx+12*(1-pull*pull), cy, status)


def dot(image, scale, x, y, color):
    pool(image, scale, x, y, 6, 5, .35)
    r = 2.35*scale
    ImageDraw.Draw(image).ellipse((x*scale-r, y*scale-r, x*scale+r, y*scale+r), fill=color)
