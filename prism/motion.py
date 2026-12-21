"""Small CPU-rendered Prism surfaces. Geometry and timing are in logical pixels."""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from .brand import Pose, artwork, dot, orbit, pool

BADGE = (114, 60)
CENTER = 25


def ease(fraction):
    """Invert x on the Mac timing curve (0.18, 0.86, 0.25, 1)."""
    if fraction <= 0 or fraction >= 1:
        return min(1, max(0, fraction))
    lo, hi = 0, 1
    for _ in range(12):
        q = (lo+hi)/2
        x = q*(3*(1-q)*((1-q)*.18+q*.25)+q*q)
        if x < fraction:
            lo = q
        else:
            hi = q
    return q*(3*(1-q)*((1-q)*.86+q)+q*q)


def heights(count, elapsed, level, reduced=False):
    t = .37 if reduced else elapsed
    gain = .82 if reduced else .32 + .76*math.sqrt(min(1, max(0, level)))
    values = []
    for i in range(count):
        x = i/max(1, count-1)
        envelope = max(0, math.sin(math.pi*x))**.64
        voice = (.45*math.sin(t*12.1-i*1.03) + .31*math.sin(t*17.3+i*1.69+.75)
                 + .24*math.sin(t*6.2-i*.41))
        lift = .85+.15*math.cos(7.8*t+3*x)
        values.append(2.4+envelope*gain*lift*(9.4+voice*8.5))
    return values


def _pulse(img, k, cx, cy, t, level, expanded, reduced):
    onset = min(1, max(0, t/.135))
    beat = .4 if reduced else .36+.20*math.sin(4.9*t-.65)+.44*level
    w = 78 if reduced else 60+18*(1-(1-onset)**3)
    if not expanded:
        strength = .49+.31*beat
        pool(img, k, cx, cy+8, w/2+14, 21, strength, True)
        for side in (-1, 1):
            pool(img, k, cx+side*(w/2-7), cy+2, 20, 18, strength*.78, True)
        ImageDraw.Draw(img).rounded_rectangle(((cx-w/2)*k, (cy-13)*k, (cx+w/2)*k, (cy+13)*k),
                                               radius=13*k, fill="#06162f")
        pool(img, k, cx, cy+7, 30, 7, .17+.06*beat, True)
    n, pitch, width, gain = (19,3.9,2.25,1.15) if expanded else (15,(w-22)/14,2.35,.97)
    values = heights(n, t, level, reduced)
    colors = ((53,139,255), (82,217,255), (206,253,255), (81,227,255), (82,143,255))
    bars = Image.new("RGBA", img.size)
    draw = ImageDraw.Draw(bars)
    for i, value in enumerate(values):
        x, r = (cx+(i-(n-1)/2)*pitch)*k, width*k/2
        h = max(r, value*gain*k/2)
        phase = i/(n-1)*4
        a = min(3, int(phase))
        color = tuple(round(c+(d-c)*(phase-a)) for c, d in zip(colors[a], colors[a+1]))
        draw.rounded_rectangle((x-r, cy*k-h, x+r, cy*k+h), radius=r, fill=color)
    glow = Image.new("RGBA", img.size, "#0c93ff")
    glow.putalpha(bars.getchannel("A").filter(ImageFilter.GaussianBlur(k*1.8)))
    img.alpha_composite(glow)
    img.alpha_composite(bars)


@lru_cache(maxsize=6)
def _glass(w, h, corner):
    # A single gradient, clipped by a clean mask without any strokes.
    gradient = Image.linear_gradient("L").resize((256, 256))
    field = gradient.transform((w, h), Image.Transform.AFFINE, (0, 0, 0, 158/w, 97/h, 0))
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w-1, h-1), corner, fill=255)
    return Image.merge("RGBA", (field.point(lambda i: 18-12*i/255),
                                field.point(lambda i: 52-32*i/255),
                                field.point(lambda i: 97-55*i/255), mask))


def _shell(img, k, pose, f, status):
    w, h = img.width/k, img.height/k
    rem = max(0, 1-f/.82)
    p = pose.pull*rem**2
    phase = math.remainder(pose.angle, math.tau)*rem + p*(.14*pose.x-.07*pose.y)
    band = min(1, max(0, (w-44)/70))
    shell_w = w - 70*band*(1-f)
    x = (w-shell_w)/2
    y = (CENTER-13)*(1-f) + 7.6*p
    shell_h = h - (BADGE[1]-26)*(1-f) - 6*p
    shell_h = max(14, shell_h)
    mx = x+18+13*f+(4+1.6*pose.x)*p
    my = (1-f)*CENTER+26*f+(4.6+.4*pose.y)*p
    if p:
        power = p*(.85+.1*math.sin(3*phase))
        pool(img, k, mx, my, 8+36*p, 6+16.5*p, power)
        for side in (-1, 1):
            pool(img, k, mx+14*p*side, my, 7+17*p, 7+12*p, power*.8)
    glass = _glass(round(shell_w*k), round(shell_h*k), round(min(shell_h/2, 13+7*f)*k))
    # Animated highlights stay underneath the mark, inside the glass.
    if f < 1:
        glass = glass.copy()
        alpha = glass.getchannel("A")
        pool(glass, k, mx-x, my-y, 21, 21, .29*(1-p)*(1-f), True)
        if p:
            for side in (-1, 1):
                pool(glass, k, shell_w/2+side*14*math.sin(phase), shell_h/2+side*14, 27, 12, .55*p)
        glass.putalpha(alpha)
    img.alpha_composite(glass, (round(x*k), round(y*k)))
    if f < .99:
        orbit(img, k, p, phase, center=(mx, my), diameter=20.5+9.5*f)
    else:
        side = round(30*k)
        logo = artwork("glyph").resize((side, side), Image.Resampling.LANCZOS)
        img.alpha_composite(logo, (round(mx*k-side/2), round(my*k-side/2)))
    if status:
        # Keep the status light with the travelling mark, even at mid-expansion.
        dot(img, k, mx+15*(1-p*p), my+f*8, status)


def surface(scale, size, pose=None, *, progress=0, status=None, listening=False,
            expanded=False, elapsed=0, level=0, reduced=False):
    """Draw only the shell or live waveform. Never snapshot the user's desktop or text."""
    target = tuple(round(v*scale) for v in size)
    supersample = 2 if size[0] <= 150 and scale < 2.5 else 1
    k = scale*supersample
    img = Image.new("RGBA", tuple(v*supersample for v in target))
    if listening:
        _pulse(img, k, size[0]/2, size[1]/2 if expanded else CENTER, elapsed, level, expanded, reduced)
    else:
        _shell(img, k, Pose() if reduced or pose is None else pose, progress, status)
    if supersample > 1:
        return img.resize(target, Image.Resampling.LANCZOS)
    return img


@lru_cache(maxsize=8)
def _threshold(size):
    # An ordered opacity mask for Win32's single transparent color. No dark
    # backplate is blended into partially transparent edge pixels.
    tile = Image.new("L", (4, 4))
    tile.putdata([8 + 16*i for i in (0,8,2,10, 12,4,14,6, 3,11,1,9, 15,7,13,5)])
    mask = Image.new("L", size)
    mask.paste(tile)
    step = 4
    while step < max(size):
        mask.paste(mask.crop((0, 0, step, step)), (step, 0))
        mask.paste(mask.crop((0, 0, 2*step, step)), (0, step))
        step *= 2
    return mask


def color_key(image):
    from PIL import ImageChops

    out = image.copy()
    out.putalpha(ImageChops.subtract(image.getchannel("A"), _threshold(image.size)).point(lambda n: 255 if n else 0))
    return out


class AlphaLayer:
    """Win32 compositing surface owned by the Tk window, with no input or focus.

    Tk's transparent color cannot represent the long, translucent falloff of
    the light. Draw the badge *once* on a layered STATIC instead. The canvas
    retains just a small solid hit area below it and owns every interaction.
    """
    def __init__(self, widget):
        import ctypes as c
        from ctypes import wintypes as w

        self._user = u = c.WinDLL("user32", use_last_error=True)
        self._gdi = g = c.WinDLL("gdi32", use_last_error=True)
        p, i, d = c.c_void_p, c.c_int, w.DWORD

        def declare(fn, result, *args):
            fn.restype, fn.argtypes = result, args

        declare(u.GetAncestor, p, p, d)
        declare(u.CreateWindowExW, p, d, w.LPCWSTR, w.LPCWSTR, d, i, i, i, i, p, p, p, p)
        declare(u.DestroyWindow, i, p)
        declare(u.ShowWindow, i, p, i)
        declare(u.UpdateLayeredWindow, i, p, p, p, p, p, p, d, p, d)
        declare(g.CreateCompatibleDC, p, p)
        declare(g.CreateDIBSection, p, p, p, d, p, p, d)
        declare(g.SelectObject, p, p, p)
        declare(g.DeleteObject, i, p)
        declare(g.DeleteDC, i, p)

        owner = u.GetAncestor(widget.winfo_id(), 2)  # GA_ROOT
        if not owner:
            raise c.WinError(c.get_last_error())
        # WS_EX_NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT, WS_POPUP.
        self._window = u.CreateWindowExW(0x080800A0, "STATIC", "", 0x80000000,
                                         0, 0, 1, 1, owner, None, None, None)
        if not self._window:
            raise c.WinError(c.get_last_error())
        self.visible = False

    def show(self, image, x, y):
        import ctypes as c
        import struct
        from ctypes import wintypes as w

        width, height = image.size
        pixels = image.convert("RGBa").tobytes("raw", "BGRa")
        # Top-down, premultiplied 32-bit BGRA. Windows copies the pixels on
        # UpdateLayeredWindow; no bitmap, DC or caller buffer escapes this call.
        info = c.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height,
                                                   1, 32, 0, len(pixels), 0, 0, 0, 0))
        bits = c.c_void_p()
        g, u = self._gdi, self._user
        dc = g.CreateCompatibleDC(None)
        if not dc:
            raise c.WinError(c.get_last_error())
        bitmap = old = None
        try:
            bitmap = g.CreateDIBSection(dc, info, 0, c.byref(bits), None, 0)
            if not bitmap or not bits.value:
                raise c.WinError(c.get_last_error())
            old = g.SelectObject(dc, bitmap)
            if not old:
                raise c.WinError(c.get_last_error())
            c.memmove(bits, pixels, len(pixels))
            # BLENDFUNCTION: AC_SRC_OVER, 0, 255, AC_SRC_ALPHA.
            blend = (c.c_ubyte*4)(0, 0, 255, 1)
            if not u.UpdateLayeredWindow(self._window, None, c.byref(w.POINT(x, y)),
                                         c.byref(w.SIZE(width, height)), dc,
                                         c.byref(w.POINT(0, 0)), 0, blend, 2):
                raise c.WinError(c.get_last_error())
        finally:
            if old:
                g.SelectObject(dc, old)
            if bitmap:
                g.DeleteObject(bitmap)
            g.DeleteDC(dc)
        if not self.visible:
            u.ShowWindow(self._window, 4)  # SW_SHOWNOACTIVATE
            self.visible = True

    def hide(self):
        if self.visible:
            self._user.ShowWindow(self._window, 0)
            self.visible = False

    def close(self):
        if self._window:
            self._user.DestroyWindow(self._window)
            self._window = None
            self.visible = False
