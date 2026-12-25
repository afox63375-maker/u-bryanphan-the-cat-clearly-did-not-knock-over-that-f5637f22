#!/usr/bin/env python3
"""The Cat Clearly Did Not Knock Over That Mug.

A single square picture rendered with the Python standard library only.
Shapes are scanline-rasterised into an RGB buffer at 2x resolution and
box-downsampled to 1024x1024, which gives smooth anti-aliased edges.
The PNG container is written by hand (zlib + struct); no image library
is involved at any point.

Scene: a very composed orange tabby sits bolt upright at a kitchen
table, one paw pressed to its own chest, the other frozen mid-air
pointedly not touching the large mug lying on its side beside it.
Coffee is still pouring into a glossy puddle, and two coffee
paw-prints trail from the puddle straight back to the cat.
"""

import math
import os
import struct
import zlib

SIZE = 1024          # final image is SIZE x SIZE
SS = 2               # supersampling factor while drawing
W = SIZE * SS        # drawing-buffer width/height


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    """Blend two RGB tuples."""
    return (int(lerp(c1[0], c2[0], t)),
            int(lerp(c1[1], c2[1], t)),
            int(lerp(c1[2], c2[2], t)))


class Canvas:
    """An RGB pixel buffer with scanline shape rasterisation.

    All public coordinates are in final-image (1024) space; they are
    scaled by SS internally.
    """

    def __init__(self):
        self.buf = bytearray(W * W * 3)

    # -- low level -----------------------------------------------------
    def _span(self, y, x0, x1, color, alpha=1.0):
        """Fill one horizontal run on drawing-buffer row y."""
        if y < 0 or y >= W:
            return
        x0 = max(0, x0)
        x1 = min(W - 1, x1)
        if x1 < x0:
            return
        base = y * W * 3
        if alpha >= 0.999:
            seg = bytes(color) * (x1 - x0 + 1)
            self.buf[base + x0 * 3: base + (x1 + 1) * 3] = seg
        else:
            inv = 1.0 - alpha
            r, g, b = color
            buf = self.buf
            for x in range(x0, x1 + 1):
                i = base + x * 3
                buf[i] = int(buf[i] * inv + r * alpha)
                buf[i + 1] = int(buf[i + 1] * inv + g * alpha)
                buf[i + 2] = int(buf[i + 2] * inv + b * alpha)

    @staticmethod
    def _clip_interval(y, clip):
        """X interval of a clip ellipse (cx, cy, rx, ry) on row y,
        in drawing-buffer coordinates, or None."""
        cx, cy, rx, ry = (v * SS for v in clip)
        dy = (y - cy) / ry
        if dy <= -1.0 or dy >= 1.0:
            return None
        dx = rx * math.sqrt(1.0 - dy * dy)
        return (cx - dx, cx + dx)

    # -- shapes --------------------------------------------------------
    def rect(self, x, y, w, h, color, alpha=1.0):
        x0, x1 = int(x * SS), int((x + w) * SS) - 1
        for yy in range(int(y * SS), int((y + h) * SS)):
            self._span(yy, x0, x1, color, alpha)

    def vgradient(self, x, y, w, h, top, bottom):
        """Vertical gradient rectangle."""
        y0, y1 = int(y * SS), int((y + h) * SS)
        x0, x1 = int(x * SS), int((x + w) * SS) - 1
        span = max(1, y1 - y0 - 1)
        for yy in range(y0, y1):
            self._span(yy, x0, x1, mix(top, bottom, (yy - y0) / span))

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0, rot=0.0,
                clip=None, grad=None):
        """Filled ellipse, optionally rotated (radians), clipped to an
        axis-aligned ellipse, or filled with a vertical gradient
        grad=(top_color, bottom_color)."""
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        reach = math.hypot(rx, ry) + 2
        cosr, sinr = math.cos(rot), math.sin(rot)
        y_lo = max(0, int(cy - reach))
        y_hi = min(W - 1, int(cy + reach))
        for y in range(y_lo, y_hi + 1):
            dy = y - cy
            # Solve ((dx cos + dy sin)/rx)^2 + ((-dx sin + dy cos)/ry)^2 = 1
            a = (cosr / rx) ** 2 + (sinr / ry) ** 2
            b = 2.0 * dy * sinr * cosr * (1.0 / rx ** 2 - 1.0 / ry ** 2)
            c = dy * dy * ((sinr / rx) ** 2 + (cosr / ry) ** 2) - 1.0
            disc = b * b - 4.0 * a * c
            if disc < 0:
                continue
            root = math.sqrt(disc)
            x0 = cx + (-b - root) / (2.0 * a)
            x1 = cx + (-b + root) / (2.0 * a)
            if clip is not None:
                iv = self._clip_interval(y, clip)
                if iv is None:
                    continue
                x0, x1 = max(x0, iv[0]), min(x1, iv[1])
            col = color
            if grad is not None:
                t = min(1.0, max(0.0, (y - (cy - ry)) / (2.0 * ry)))
                col = mix(grad[0], grad[1], t)
            self._span(y, int(math.ceil(x0)), int(math.floor(x1)),
                       col, alpha)

    def polygon(self, points, color, alpha=1.0, clip=None):
        """Filled polygon from (x, y) points in image space."""
        pts = [(x * SS, y * SS) for x, y in points]
        ys = [p[1] for p in pts]
        y_lo = max(0, int(min(ys)))
        y_hi = min(W - 1, int(max(ys)))
        n = len(pts)
        for y in range(y_lo, y_hi + 1):
            yc = y + 0.5
            nodes = []
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                if (y1 <= yc < y2) or (y2 <= yc < y1):
                    nodes.append(x1 + (yc - y1) * (x2 - x1) / (y2 - y1))
            if len(nodes) < 2:
                continue
            nodes.sort()
            iv = self._clip_interval(y, clip) if clip else None
            if clip is not None and iv is None:
                continue
            for i in range(0, len(nodes) - 1, 2):
                x0, x1 = nodes[i], nodes[i + 1]
                if iv is not None:
                    x0, x1 = max(x0, iv[0]), min(x1, iv[1])
                self._span(y, int(math.ceil(x0)), int(math.floor(x1)),
                           color, alpha)

    def thick_line(self, points, width, color, alpha=1.0, clip=None):
        """A polyline stroked with round joints and caps."""
        r = width / 2.0
        for i in range(len(points) - 1):
            (x1, y1), (x2, y2) = points[i], points[i + 1]
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / length * r, dx / length * r
            self.polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                          (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)],
                         color, alpha, clip)
        for x, y in points:
            self.ellipse(x, y, r, r, color, alpha, clip=clip)

    def bezier(self, p0, p1, p2, p3=None, steps=40):
        """Sample a quadratic (p3 None) or cubic Bezier curve."""
        pts = []
        for i in range(steps + 1):
            t = i / steps
            u = 1.0 - t
            if p3 is None:
                x = u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0]
                y = u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]
            else:
                x = (u ** 3 * p0[0] + 3 * u * u * t * p1[0]
                     + 3 * u * t * t * p2[0] + t ** 3 * p3[0])
                y = (u ** 3 * p0[1] + 3 * u * u * t * p1[1]
                     + 3 * u * t * t * p2[1] + t ** 3 * p3[1])
            pts.append((x, y))
        return pts

    def curve(self, p0, p1, p2, width, color, alpha=1.0, p3=None,
              clip=None):
        """Stroked Bezier curve."""
        self.thick_line(self.bezier(p0, p1, p2, p3), width, color,
                        alpha, clip)

    def blob(self, cx, cy, rx, ry, wobbles, color, alpha=1.0):
        """An irregular rounded blob (puddles, splashes)."""
        pts = []
        steps = 72
        for i in range(steps):
            ang = 2.0 * math.pi * i / steps
            f = 1.0
            for freq, amp, phase in wobbles:
                f += amp * math.sin(freq * ang + phase)
            pts.append((cx + rx * f * math.cos(ang),
                        cy + ry * f * math.sin(ang)))
        self.polygon(pts, color, alpha)

    # -- output --------------------------------------------------------
    def downsample(self):
        """Box-downsample the SS buffer to SIZE x SIZE, with a gentle
        vignette folded in."""
        src = self.buf
        out = bytearray(SIZE * SIZE * 3)
        half = SIZE / 2.0
        for y in range(SIZE):
            row0 = (2 * y) * W * 3
            row1 = (2 * y + 1) * W * 3
            orow = y * SIZE * 3
            dy = (y - half) / half
            for x in range(SIZE):
                i0 = row0 + 6 * x
                i1 = row1 + 6 * x
                o = orow + 3 * x
                dx = (x - half) / half
                d2 = dx * dx + dy * dy
                vig = 1.0 - 0.16 * max(0.0, d2 - 0.55)
                out[o] = int((src[i0] + src[i0 + 3] + src[i1]
                              + src[i1 + 3]) * 0.25 * vig)
                out[o + 1] = int((src[i0 + 1] + src[i0 + 4] + src[i1 + 1]
                                  + src[i1 + 4]) * 0.25 * vig)
                out[o + 2] = int((src[i0 + 2] + src[i0 + 5] + src[i1 + 2]
                                  + src[i1 + 5]) * 0.25 * vig)
        return out


def write_png(path, pixels):
    """Write an 8-bit RGB PNG by hand."""
    raw = bytearray()
    stride = SIZE * 3
    for y in range(SIZE):
        raw.append(0)  # filter: none
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE,
                                         8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


# ----------------------------------------------------------------------
# Palette
# ----------------------------------------------------------------------
CREAM = (255, 238, 210)
WALL_TOP = (252, 236, 205)
WALL_BOT = (240, 208, 165)
TEAL_DARK = (24, 92, 102)
TEAL = (32, 142, 152)
TEAL_LIGHT = (96, 196, 198)
WOOD_TOP = (172, 112, 64)
WOOD_BOT = (116, 68, 36)
WOOD_LINE = (88, 50, 26)
FUR_LIGHT = (250, 172, 82)
FUR = (238, 138, 52)
FUR_DARK = (196, 94, 32)
STRIPE = (176, 80, 28)
PINK = (246, 152, 152)
PINK_DEEP = (226, 110, 118)
COFFEE = (64, 36, 20)
COFFEE_LIGHT = (104, 62, 34)
INK = (58, 34, 22)
SHADOW = (70, 40, 22)
WHITE = (255, 252, 244)


def draw_room(c):
    """Warm kitchen wall, morning window on the left, a framed fish."""
    c.vgradient(0, 0, SIZE, 575, WALL_TOP, WALL_BOT)
    # soft sun rays slanting in from the window
    c.polygon([(90, 120), (360, 90), (760, 560), (300, 575)],
              WHITE, alpha=0.10)
    c.polygon([(70, 300), (330, 260), (620, 575), (180, 575)],
              WHITE, alpha=0.08)

    # window: frame, glowing panes, cross bars, sill
    c.rect(48, 52, 316, 396, TEAL_DARK)
    c.vgradient(68, 72, 276, 356, (196, 230, 222), (252, 244, 196))
    c.ellipse(150, 150, 46, 46, (255, 226, 140))          # morning sun
    c.ellipse(150, 150, 66, 66, (255, 226, 140), alpha=0.35)
    c.ellipse(268, 140, 58, 24, WHITE, alpha=0.85)        # clouds
    c.ellipse(300, 122, 40, 20, WHITE, alpha=0.85)
    c.ellipse(120, 300, 52, 20, WHITE, alpha=0.7)
    c.ellipse(182, 432, 112, 42, (140, 196, 150))         # distant hill
    c.ellipse(292, 442, 76, 34, (112, 178, 132))
    # frame and mullions redrawn over the scenery so nothing spills out
    c.rect(48, 52, 316, 20, TEAL_DARK)
    c.rect(48, 52, 20, 396, TEAL_DARK)
    c.rect(344, 52, 20, 396, TEAL_DARK)
    c.rect(48, 428, 316, 20, TEAL_DARK)
    c.rect(196, 72, 18, 356, TEAL_DARK)                    # mullions
    c.rect(68, 238, 276, 18, TEAL_DARK)
    c.rect(36, 448, 340, 22, TEAL_DARK)                    # sill
    # little plant on the sill, at the end the cat is not blocking
    c.polygon([(104, 448), (112, 406), (156, 406), (164, 448)],
              (198, 96, 64))
    for dx, dy, rot in ((-24, -32, -0.7), (0, -46, 0.0), (24, -32, 0.7)):
        c.ellipse(134 + dx, 406 + dy, 15, 32, (74, 156, 96), rot=rot)

    # framed picture of a fish, upper right
    c.rect(742, 76, 216, 172, (120, 74, 42))
    c.rect(758, 92, 184, 140, (250, 242, 220))
    c.ellipse(838, 162, 56, 30, TEAL)
    c.polygon([(886, 162), (926, 130), (926, 194)], TEAL)
    c.ellipse(806, 154, 7, 7, INK)
    c.curve((792, 176), (806, 186), (824, 178), 5, TEAL_DARK)
    for bx, by, br in ((786, 116, 8), (812, 104, 6), (906, 116, 7)):
        c.ellipse(bx, by, br, br, TEAL_LIGHT, alpha=0.8)

    # skirting board where wall meets table
    c.rect(0, 540, SIZE, 34, TEAL_DARK, alpha=0.55)


def draw_table(c):
    """Wooden tabletop filling the lower half, in loose perspective."""
    c.polygon([(0, 568), (SIZE, 528), (SIZE, SIZE), (0, SIZE)], WOOD_TOP)
    # tonal bands get darker toward the viewer
    for i in range(10):
        t = i / 10.0
        y_top = lerp(568, SIZE, t * t)
        c.polygon([(0, y_top), (SIZE, y_top - 40 * (1 - t)),
                   (SIZE, SIZE), (0, SIZE)],
                  mix(WOOD_TOP, WOOD_BOT, t), alpha=0.55)
    c.thick_line([(0, 568), (SIZE, 528)], 7, (214, 154, 96))  # back edge
    # plank seams converging slightly
    for x_top, x_bot in ((90, -60), (300, 190), (520, 470),
                         (730, 760), (920, 1040)):
        c.thick_line([(x_top, 560 - x_top * 0.04), (x_bot, SIZE)],
                     5, WOOD_LINE, alpha=0.35)
    # a few grain strokes
    for pts in ([(60, 700), (240, 688), (420, 696)],
                [(640, 640), (820, 628), (990, 636)],
                [(80, 880), (300, 866), (470, 876)],
                [(700, 900), (880, 888), (1010, 896)]):
        c.curve(pts[0], pts[1], pts[2], 4, WOOD_LINE, alpha=0.28)


def paw_print(c, cx, cy, scale, rot, color=COFFEE, alpha=0.88):
    """One paw-print: main pad plus four toes."""
    cosr, sinr = math.cos(rot), math.sin(rot)

    def place(dx, dy):
        return (cx + (dx * cosr - dy * sinr) * scale,
                cy + (dx * sinr + dy * cosr) * scale)

    x, y = place(0, 10)
    c.ellipse(x, y, 24 * scale, 18 * scale, color, alpha=alpha, rot=rot)
    for dx, dy in ((-30, -14), (-11, -24), (11, -24), (30, -14)):
        x, y = place(dx, dy)
        c.ellipse(x, y, 10 * scale, 13 * scale, color, alpha=alpha,
                  rot=rot)


def draw_spill(c):
    """Glossy puddle, splash droplets and the incriminating prints."""
    c.blob(835, 962, 215, 58,
           [(3, 0.10, 0.6), (5, 0.06, 2.1), (8, 0.03, 4.0)],
           COFFEE)
    c.blob(820, 952, 180, 42,
           [(3, 0.08, 1.2), (6, 0.05, 0.3)], COFFEE_LIGHT, alpha=0.55)
    # glossy highlights
    c.ellipse(745, 945, 74, 13, WHITE, alpha=0.30, rot=-0.06)
    c.ellipse(905, 972, 52, 9, WHITE, alpha=0.22, rot=0.05)
    c.ellipse(690, 972, 26, 6, WHITE, alpha=0.25)
    # splash droplets flung clear of the puddle
    for x, y, r in ((618, 905, 9), (652, 878, 6), (985, 895, 8),
                    (1010, 935, 6), (600, 952, 6), (955, 862, 5)):
        c.ellipse(x, y, r, r * 0.75, COFFEE, alpha=0.9)
        c.ellipse(x - r * 0.3, y - r * 0.3, r * 0.32, r * 0.24,
                  WHITE, alpha=0.5)


def draw_cat(c):
    """The suspect: bolt upright, composed, enormously innocent."""
    head_clip = (365, 365, 178, 165)
    body_clip = (365, 705, 212, 268)

    # soft shadow pooling under the cat
    c.ellipse(372, 962, 268, 56, SHADOW, alpha=0.30)

    # ears (behind the head), inner-ear pink
    c.polygon([(238, 308), (222, 122), (352, 208)], FUR)
    c.polygon([(492, 308), (508, 122), (378, 208)], FUR)
    c.polygon([(256, 282), (246, 162), (326, 216)], PINK)
    c.polygon([(474, 282), (484, 162), (404, 216)], PINK)
    c.polygon([(256, 282), (246, 162), (326, 216)], PINK_DEEP,
               alpha=0.35)

    # haunches and upright chest
    c.ellipse(365, 782, 238, 222, FUR, grad=(FUR_LIGHT, FUR))
    c.ellipse(365, 655, 182, 238, FUR, grad=(FUR_LIGHT, FUR))
    # flank stripes, clipped to the body silhouette
    for side in (-1, 1):
        for i, yy in enumerate((600, 672, 744, 816)):
            x0 = 365 + side * 205
            x1 = 365 + side * (128 - i * 6)
            c.curve((x0, yy), (365 + side * 168, yy + 26), (x1, yy + 8),
                    24, STRIPE, alpha=0.50, clip=body_clip)
    # cream bib
    c.ellipse(365, 722, 96, 168, CREAM)
    c.ellipse(365, 700, 96, 168, WHITE, alpha=0.25)

    # hind feet planted primly at the sides
    for fx in (188, 542):
        c.ellipse(fx, 948, 96, 46, FUR_LIGHT)
        c.ellipse(fx, 956, 78, 34, CREAM)
        for tx in (-34, 0, 34):
            c.thick_line([(fx + tx, 928), (fx + tx, 952)], 6,
                         FUR_DARK, alpha=0.55)

    # tail curled neatly around the front paws, tip tucked in
    tail = c.bezier((158, 838), (168, 986), (452, 992), (588, 902),
                    steps=48)
    c.thick_line(tail, 68, FUR_DARK)
    c.thick_line(tail, 56, FUR)
    for i in range(6, 46, 8):  # tail bands
        x, y = tail[i]
        c.thick_line([(x - 6, y - 26), (x + 8, y + 26)], 15,
                     STRIPE, alpha=0.65)
    c.ellipse(588, 900, 30, 22, (252, 214, 160), rot=-0.7)  # tail tip

    # left foreleg bent, paw pressed to its own chest: "who, me?"
    c.curve((262, 596), (238, 706), (338, 724), 74, FUR)
    c.curve((262, 596), (238, 706), (338, 724), 74, FUR_LIGHT,
            alpha=0.35)
    c.ellipse(358, 728, 63, 51, FUR_DARK, alpha=0.35, rot=-0.45)
    c.ellipse(356, 722, 60, 48, CREAM, rot=-0.45)
    for tx, ty in ((-30, -16), (-6, -26), (20, -20)):
        c.thick_line([(356 + tx, 722 + ty), (356 + tx + 8, 722 + ty + 22)],
                     6, FUR_DARK, alpha=0.5)

    # right foreleg frozen mid-air, pointedly NOT touching the mug
    c.curve((478, 596), (566, 626), (622, 556), 74, FUR)
    c.curve((478, 596), (566, 626), (622, 556), 74, FUR_LIGHT,
            alpha=0.35)
    c.ellipse(640, 532, 56, 64, CREAM, rot=0.35)   # raised paw, pad out
    c.ellipse(640, 548, 24, 20, PINK, rot=0.35)    # main bean
    for tx, ty in ((-34, -34), (-6, -46), (24, -40)):
        c.ellipse(640 + tx, 532 + ty, 12, 15, PINK, rot=0.35)
    # one guilty coffee droplet clinging to the raised paw
    c.polygon([(668, 578), (656, 606), (680, 606)], COFFEE)
    c.ellipse(668, 608, 13, 12, COFFEE)
    c.ellipse(663, 603, 4, 4, WHITE, alpha=0.6)

    # head
    c.ellipse(365, 365, 178, 165, FUR, grad=(FUR_LIGHT, FUR))
    c.ellipse(300, 292, 110, 80, WHITE, alpha=0.16)  # window-light sheen
    # forehead tabby stripes
    for sx, lean in ((308, -14), (365, 0), (422, 14)):
        c.curve((sx, 208), (sx + lean, 248), (sx + lean, 292), 19,
                STRIPE, alpha=0.55, clip=head_clip)
    # cheek stripes
    for side in (-1, 1):
        for yy in (408, 448):
            c.curve((365 + side * 172, yy), (365 + side * 138, yy + 10),
                    (365 + side * 112, yy + 4), 15, STRIPE, alpha=0.45,
                    clip=head_clip)
    # blush
    c.ellipse(248, 452, 40, 22, PINK, alpha=0.38)
    c.ellipse(482, 452, 40, 22, PINK, alpha=0.38)
    # cream muzzle
    c.ellipse(365, 462, 108, 66, CREAM)
    c.ellipse(322, 448, 52, 40, CREAM)
    c.ellipse(408, 448, 52, 40, CREAM)

    # enormous innocent eyes, staring straight at the viewer
    for ex in (288, 442):
        c.ellipse(ex, 378, 54, 60, WHITE)
        c.ellipse(ex, 382, 42, 50, (86, 168, 96))        # green iris
        c.ellipse(ex, 382, 42, 50, (46, 120, 66), alpha=0.35)
        c.ellipse(ex, 384, 21, 32, (26, 20, 18))          # pupil
        c.ellipse(ex - 14, 356, 13, 13, WHITE)            # highlights
        c.ellipse(ex + 13, 402, 7, 7, WHITE, alpha=0.9)
        # upper lid line and a raised, blameless eyebrow
        c.curve((ex - 52, 362), (ex, 314), (ex + 52, 362), 9, INK,
                alpha=0.75)
        c.curve((ex - 46, 298), (ex, 272), (ex + 46, 298), 11,
                STRIPE, alpha=0.8)

    # nose and the tiny round "o" of a cat who saw nothing
    c.polygon([(338, 438), (392, 438), (365, 470)], PINK_DEEP)
    c.ellipse(365, 442, 27, 12, PINK_DEEP)
    c.ellipse(354, 438, 9, 5, WHITE, alpha=0.55)
    c.thick_line([(365, 470), (365, 484)], 6, INK, alpha=0.7)
    c.ellipse(365, 502, 17, 21, (96, 48, 40))
    c.ellipse(365, 506, 10, 13, (140, 74, 66))

    # whiskers fanned wide in alarm
    for side in (-1, 1):
        for dy, lift in ((-16, -34), (2, -6), (20, 24)):
            c.curve((365 + side * 62, 458 + dy),
                    (365 + side * 150, 452 + dy + lift * 0.4),
                    (365 + side * 238, 446 + dy + lift), 6, WHITE,
                    alpha=0.92)


def draw_mug(c):
    """The victim: a large teal mug on its side, still pouring."""
    c.ellipse(812, 928, 218, 44, SHADOW, alpha=0.28)

    # handle looped up in the air
    c.curve((772, 662), (742, 528), (902, 516), 40, TEAL_DARK,
            p3=(928, 706))
    c.curve((772, 662), (742, 528), (902, 516), 28, TEAL, p3=(928, 706))
    c.curve((764, 640), (748, 552), (856, 532), 9, TEAL_LIGHT,
            alpha=0.8, p3=(908, 640))

    # cylindrical body, axis tilted down toward the rim
    base = (700, 745)
    rim = (895, 835)
    up = (45, -98)      # perpendicular offset toward the top side
    down = (-45, 98)
    body = [(base[0] + up[0], base[1] + up[1]),
            (rim[0] + up[0], rim[1] + up[1]),
            (rim[0] + down[0], rim[1] + down[1]),
            (base[0] + down[0], base[1] + down[1])]
    c.polygon(body, TEAL)
    # glazed highlight band along the top, shade along the bottom
    c.polygon([(base[0] + 38, base[1] - 84), (rim[0] + 38, rim[1] - 84),
               (rim[0] + 12, rim[1] - 30), (base[0] + 12, base[1] - 30)],
              WHITE, alpha=0.28)
    c.polygon([(base[0] - 14, base[1] + 34), (rim[0] - 14, rim[1] + 34),
               (rim[0] - 42, rim[1] + 92), (base[0] - 42, base[1] + 92)],
              TEAL_DARK, alpha=0.45)
    # a cream paw-print emblem on the mug, now sadly prophetic
    paw_print(c, 792, 778, 0.85, 0.43, color=CREAM, alpha=0.9)
    # base disc and rim
    c.ellipse(base[0], base[1], 44, 108, TEAL_DARK, rot=0.43)
    c.ellipse(base[0] - 6, base[1] - 4, 34, 92, TEAL, rot=0.43)
    c.ellipse(rim[0], rim[1], 46, 110, CREAM, rot=0.43)
    c.ellipse(rim[0], rim[1], 34, 92, COFFEE, rot=0.43)
    c.ellipse(rim[0] - 8, rim[1] - 26, 18, 52, COFFEE_LIGHT,
               alpha=0.8, rot=0.43)
    c.curve((rim[0] + 18, rim[1] - 92), (rim[0] + 40, rim[1] - 58),
            (rim[0] + 42, rim[1] - 18), 8, WHITE, alpha=0.55)

    # the last of the coffee, still pouring from the lower lip
    stream = c.bezier((908, 918), (930, 946), (936, 972), steps=24)
    for i in range(len(stream) - 1):
        wdt = lerp(24, 13, i / (len(stream) - 1))
        c.thick_line([stream[i], stream[i + 1]], wdt, COFFEE)
    c.curve((914, 926), (932, 950), (938, 970), 6, COFFEE_LIGHT,
            alpha=0.9)
    # ripple where the stream lands
    c.ellipse(938, 978, 44, 11, COFFEE_LIGHT, alpha=0.8)
    c.ellipse(938, 978, 26, 7, WHITE, alpha=0.25)


def render():
    c = Canvas()
    draw_room(c)
    draw_table(c)
    draw_spill(c)
    draw_cat(c)
    # evidence: prints trailing from the spill straight back to the cat
    paw_print(c, 648, 956, 0.95, -0.55)
    paw_print(c, 552, 976, 0.80, -0.28)
    draw_mug(c)
    return c.downsample()


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), render())


if __name__ == "__main__":
    main()
