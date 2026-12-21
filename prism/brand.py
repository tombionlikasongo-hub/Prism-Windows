"""Prism's three optical facets, using the same artwork and timing as the Mac badge."""

from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent.parent / "assets"


@lru_cache(maxsize=7)
def artwork(name):
    with Image.open(ASSETS / (name + ".png")) as asset:
        return asset.convert("RGBA")


class Flight:
    """A hover reversal starts at the last rendered phase instead of snapping home."""

    def __init__(self):
        self.inside = False
        self.start = 0.0
        self.origin = (0.0, 0.0)

    def sample(self, now, inside):
        if inside != self.inside:
            self.origin = self.sample(now, self.inside)
            self.inside, self.start = inside, now
        pull, angle = self.origin
        elapsed = max(0.0, now - self.start)
        if inside:
            q = min(1.0, elapsed / 0.37)
            bloom = q * q * (3 - 2 * q)
            separation = 1 - (1 - q) ** 3 * (1 + 1.25 * q)
            return pull + (1 - pull) * separation, angle + 1.53 * elapsed + 0.36 * (1 - pull) * bloom
        q = min(1.0, elapsed / 0.31)
        fade = 1 - q * q * (3 - 2 * q)
        return pull * fade, (math.remainder(angle, math.tau) + 1.53 * elapsed) * fade


def orbit(image, scale, pull, phase, awake):
    """Composite a fresh frame. Fit the vertical excursion to the 38 px Windows hit area."""
    cx, cy = image.width / 2, image.height / 2

    def stamp(asset, x, y, size, angle=0.0, opacity=1.0):
        side = max(1, round(size * scale))
        tile = artwork(asset).resize((side, side), Image.Resampling.LANCZOS)
        if angle:
            tile = tile.rotate(-math.degrees(angle), Image.Resampling.BICUBIC, expand=True)
        if opacity < 1:
            tile.putalpha(tile.getchannel("A").point(lambda v: v * opacity))
        image.alpha_composite(
            tile, (round(cx + x * scale - tile.width / 2), round(cy + y * scale - tile.height / 2))
        )

    if pull < 0.6:
        stamp("lens", 0, 0, 7.8 + 14 * pull * pull, opacity=(1 - pull / 0.6) ** 1.4)
    rest = 26.8 * 0.205
    rx = rest + (33.2 - rest) * pull
    ry = rest + (11.3 - rest) * pull
    halo = Image.new("RGBA", image.size)
    glow = ImageDraw.Draw(halo)
    faces = []
    for i in range(3):
        angle = phase + i * math.tau / 3
        u, v = math.sin(angle), -math.cos(angle)
        x, y = u * rx, v * (ry + 0.65 * v * pull)
        tangent = math.atan2((ry + 1.3 * v * pull) * u, -rx * v)
        size = 20.5 + (0.5 + 2.8 * (1 + v)) * pull
        if pull:
            for j in range(8, 0, -1):
                r = j * scale
                px, py = cx + x * scale, cy + y * scale
                glow.ellipse(
                    (px - r, py - r * 0.78, px + r, py + r * 0.78),
                    fill=(25, 177, 255, round(116 * pull * (1 - j / 8) ** 2)),
                )
        faces.append((f"facet-{i}", x, y, size, tangent))
    image.alpha_composite(halo)
    for face in faces:
        stamp(*face)
    if awake:
        x = cx + (12 * (1 - pull * pull)) * scale
        radius = 2.1 * scale
        ImageDraw.Draw(image).ellipse((x - radius, cy - radius, x + radius, cy + radius), fill="#6df4da")
