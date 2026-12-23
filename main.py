#!/usr/bin/env python3
"""The Cat Clearly Did Not Knock Over That Mug.

A single deterministic 1024x1024 PNG, drawn with a hand-written
rasteriser and PNG encoder. Python standard library only.

Scene: a large orange house cat sits in its very best "good child"
pose -- front paws together, tail curled neatly, halo slightly
askew -- wearing the widest, most innocent eyes it can manage,
while a huge coffee mug lies on its side in the foreground and a
trail of coffee paw prints leads straight back to the suspect.
"""

import math
import os
import struct
import zlib

SIZE = 1024          # final image is SIZE x SIZE
SS = 2               # supersampling factor for anti-aliasing
W = SIZE * SS        # internal raster width/height


def _clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


class Canvas:
    """An RGB raster with a small set of filled-shape primitives.

    All public coordinates are given in final-image (1024) space and
    scaled up internally, so the drawing code reads like the picture.
    """

    def __init__(self, colour):
        self.px = bytearray(bytes(colour) * (W * W))
        self._blend_tables = {}

    # -- low level ---------------------------------------------------
    def _put(self, x, y, colour):
        if 0 <= x < W and 0 <= y < W:
            i = (y * W + x) * 3
            self.px[i] = colour[0]
            self.px[i + 1] = colour[1]
            self.px[i + 2] = colour[2]

    def _blend(self, x, y, colour, alpha):
        if 0 <= x < W and 0 <= y < W:
            i = (y * W + x) * 3
            inv = 1.0 - alpha
            self.px[i] = _clamp(self.px[i] * inv + colour[0] * alpha)
            self.px[i + 1] = _clamp(self.px[i + 1] * inv + colour[1] * alpha)
            self.px[i + 2] = _clamp(self.px[i + 2] * inv + colour[2] * alpha)

    def _scan(self, x0, y0, x1, y1, test, colour, alpha=1.0):
        """Fill every internal pixel in the box for which test() holds.

        test receives coordinates in 1024-space.
        """
        ix0 = max(0, int(math.floor(x0 * SS)))
        iy0 = max(0, int(math.floor(y0 * SS)))
        ix1 = min(W - 1, int(math.ceil(x1 * SS)))
        iy1 = min(W - 1, int(math.ceil(y1 * SS)))
        for iy in range(iy0, iy1 + 1):
            fy = (iy + 0.5) / SS
            row = iy * W
            for ix in range(ix0, ix1 + 1):
                fx = (ix + 0.5) / SS
                if test(fx, fy):
                    if alpha >= 1.0:
                        i = (row + ix) * 3
                        self.px[i] = colour[0]
                        self.px[i + 1] = colour[1]
                        self.px[i + 2] = colour[2]
                    else:
                        self._blend(ix, iy, colour, alpha)

    # -- shapes --------------------------------------------------------
    def _span(self, iy, fx0, fx1, colour, alpha):
        """Fill one internal row between two 1024-space x coordinates."""
        ix0 = max(0, int(math.ceil(fx0 * SS - 0.5)))
        ix1 = min(W - 1, int(math.floor(fx1 * SS - 0.5)))
        if ix1 < ix0:
            return
        base = iy * W * 3
        start = base + ix0 * 3
        end = base + (ix1 + 1) * 3
        if alpha >= 1.0:
            self.px[start:end] = bytes(colour) * (ix1 - ix0 + 1)
        else:
            # Blending a fixed colour at a fixed alpha is a pure
            # byte->byte map per channel, so cache translation
            # tables and let bytes.translate do the work in C.
            key = (colour, alpha)
            tables = self._blend_tables.get(key)
            if tables is None:
                inv = 1.0 - alpha
                tables = tuple(
                    bytes(_clamp(v * inv + colour[ch] * alpha)
                          for v in range(256))
                    for ch in range(3))
                self._blend_tables[key] = tables
            seg = bytearray(self.px[start:end])
            for ch in range(3):
                seg[ch::3] = seg[ch::3].translate(tables[ch])
            self.px[start:end] = seg

    def rect(self, x0, y0, x1, y1, colour, alpha=1.0):
        iy0 = max(0, int(math.ceil(y0 * SS - 0.5)))
        iy1 = min(W - 1, int(math.floor(y1 * SS - 0.5)))
        for iy in range(iy0, iy1 + 1):
            self._span(iy, x0, x1, colour, alpha)

    def _ellipse_span(self, cx, cy, rx, ry, angle, fy, limit=1.0):
        """x-interval where the (rotated) ellipse covers row fy, or None.

        Solves u^2 + v^2 <= limit as a quadratic in dx for fixed dy.
        """
        ca = math.cos(angle)
        sa = math.sin(angle)
        dy = fy - cy
        a = (ca / rx) ** 2 + (sa / ry) ** 2
        b = 2.0 * dy * ca * sa * (1.0 / rx ** 2 - 1.0 / ry ** 2)
        c = dy * dy * ((sa / rx) ** 2 + (ca / ry) ** 2) - limit
        disc = b * b - 4.0 * a * c
        if disc < 0.0:
            return None
        root = math.sqrt(disc)
        return (cx + (-b - root) / (2.0 * a), cx + (-b + root) / (2.0 * a))

    def ellipse(self, cx, cy, rx, ry, colour, alpha=1.0, angle=0.0):
        reach = max(rx, ry) + 2
        iy0 = max(0, int(math.floor((cy - reach) * SS)))
        iy1 = min(W - 1, int(math.ceil((cy + reach) * SS)))
        for iy in range(iy0, iy1 + 1):
            span = self._ellipse_span(cx, cy, rx, ry, angle,
                                      (iy + 0.5) / SS)
            if span:
                self._span(iy, span[0], span[1], colour, alpha)

    def ring(self, cx, cy, rx, ry, thickness, colour, alpha=1.0, angle=0.0):
        """Elliptical outline (used for the halo and the mug handle)."""
        inner = 1.0 - thickness / max(rx, ry)
        reach = max(rx, ry) + thickness + 2
        iy0 = max(0, int(math.floor((cy - reach) * SS)))
        iy1 = min(W - 1, int(math.ceil((cy + reach) * SS)))
        for iy in range(iy0, iy1 + 1):
            fy = (iy + 0.5) / SS
            outer = self._ellipse_span(cx, cy, rx, ry, angle, fy)
            if not outer:
                continue
            hole = self._ellipse_span(cx, cy, rx, ry, angle, fy,
                                      inner * inner)
            if hole:
                self._span(iy, outer[0], hole[0], colour, alpha)
                self._span(iy, hole[1], outer[1], colour, alpha)
            else:
                self._span(iy, outer[0], outer[1], colour, alpha)

    def polygon(self, points, colour, alpha=1.0):
        ys = [p[1] for p in points]
        n = len(points)
        iy0 = max(0, int(math.floor(min(ys) * SS)))
        iy1 = min(W - 1, int(math.ceil(max(ys) * SS)))
        for iy in range(iy0, iy1 + 1):
            fy = (iy + 0.5) / SS
            hits = []
            j = n - 1
            for i in range(n):
                xi, yi = points[i]
                xj, yj = points[j]
                if (yi > fy) != (yj > fy):
                    hits.append(xi + (fy - yi) * (xj - xi) / (yj - yi))
                j = i
            hits.sort()
            for k in range(0, len(hits) - 1, 2):
                self._span(iy, hits[k], hits[k + 1], colour, alpha)

    def thick_line(self, x0, y0, x1, y1, width, colour, alpha=1.0):
        half = width / 2.0
        dx = x1 - x0
        dy = y1 - y0
        length2 = dx * dx + dy * dy or 1.0

        def test(fx, fy):
            t = ((fx - x0) * dx + (fy - y0) * dy) / length2
            t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
            px = x0 + t * dx
            py = y0 + t * dy
            return (fx - px) ** 2 + (fy - py) ** 2 <= half * half

        pad = half + 2
        self._scan(min(x0, x1) - pad, min(y0, y1) - pad,
                   max(x0, x1) + pad, max(y0, y1) + pad,
                   test, colour, alpha)

    def arc(self, cx, cy, rx, ry, start_deg, end_deg, width, colour,
            alpha=1.0):
        """A stroked elliptical arc, drawn as short thick segments."""
        steps = max(8, int(abs(end_deg - start_deg) / 4))
        prev = None
        for s in range(steps + 1):
            a = math.radians(start_deg + (end_deg - start_deg) * s / steps)
            pt = (cx + rx * math.cos(a), cy + ry * math.sin(a))
            if prev is not None:
                self.thick_line(prev[0], prev[1], pt[0], pt[1],
                                width, colour, alpha)
            prev = pt

    def rounded_rect(self, x0, y0, x1, y1, radius, colour, alpha=1.0):
        r = min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
        iy0 = max(0, int(math.floor(y0 * SS)))
        iy1 = min(W - 1, int(math.ceil(y1 * SS)))
        for iy in range(iy0, iy1 + 1):
            fy = (iy + 0.5) / SS
            if fy < y0 or fy > y1:
                continue
            cy = min(max(fy, y0 + r), y1 - r)
            dy = fy - cy
            inset = r - math.sqrt(max(0.0, r * r - dy * dy))
            self._span(iy, x0 + inset, x1 - inset, colour, alpha)

    # -- finishing -----------------------------------------------------
    def downsample(self):
        """Box-average the supersampled raster down to SIZE x SIZE."""
        out = bytearray(SIZE * SIZE * 3)
        src = self.px
        stride = W * 3
        for y in range(SIZE):
            top = (y * SS) * stride
            for x in range(SIZE):
                i = top + x * SS * 3
                o = (y * SIZE + x) * 3
                for c in range(3):
                    total = (src[i + c] + src[i + 3 + c]
                             + src[i + stride + c] + src[i + stride + 3 + c])
                    out[o + c] = (total + 2) // 4
        return bytes(out)


# A tiny hand-drawn 5x7 bitmap font -- only the glyphs the wall sign
# needs, each row a 5-bit string. Drawn as chunky squares so the
# words stay perfectly legible at thumbnail size.
GLYPHS = {
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    " ": ("00000",) * 7,
}


def draw_text(canvas, text, cx, top, cell, colour):
    """Draw centred bitmap text; `cell` is the size of one font pixel."""
    width = (len(text) * 6 - 1) * cell
    x = cx - width / 2.0
    for ch in text:
        glyph = GLYPHS[ch]
        for row_i, row in enumerate(glyph):
            for col_i, bit in enumerate(row):
                if bit == "1":
                    px = x + col_i * cell
                    py = top + row_i * cell
                    canvas.rect(px, py, px + cell, py + cell, colour)
        x += 6 * cell


# ----------------------------------------------------------------------
# Palette: a warm, dark kitchen so the bright orange cat pops, and a
# red mug so the crime scene reads instantly from a thumbnail.
# ----------------------------------------------------------------------
WALL = (34, 70, 80)
WALL_DARK = (27, 56, 66)
TABLE = (150, 96, 56)
TABLE_DARK = (122, 75, 42)
CREAM = (252, 240, 214)
CAT = (244, 154, 62)
CAT_DARK = (214, 112, 36)
CAT_DEEP = (178, 84, 28)
PINK = (244, 150, 158)
BLUSH = (246, 130, 130)
INK = (43, 30, 24)
MUG = (205, 52, 58)
MUG_DARK = (160, 36, 44)
COFFEE = (72, 40, 20)
COFFEE_LIGHT = (122, 76, 40)
GOLD = (252, 205, 72)
GREEN = (64, 160, 96)


def paw_print(c, cx, cy, scale, angle, colour, alpha=1.0):
    """One little paw print: a main pad with four toe beans."""
    ca, sa = math.cos(angle), math.sin(angle)

    def place(dx, dy):
        return (cx + (dx * ca - dy * sa) * scale,
                cy + (dx * sa + dy * ca) * scale)

    x, y = place(0, 8)
    c.ellipse(x, y, 20 * scale, 15 * scale, colour, alpha, angle)
    for dx, dy in ((-24, -10), (-9, -18), (8, -18), (23, -10)):
        x, y = place(dx, dy)
        c.ellipse(x, y, 8 * scale, 11 * scale, colour, alpha, angle)


def draw_room(c):
    c.rect(0, 0, SIZE, SIZE, WALL)
    # Gentle vertical wall panelling.
    for x in range(64, SIZE, 128):
        c.rect(x, 0, x + 5, 700, WALL_DARK, 0.55)
    # Tabletop the whole drama sits on.
    c.rect(0, 700, SIZE, SIZE, TABLE)
    c.rect(0, 700, SIZE, 716, TABLE_DARK)
    for y in (790, 880, 965):
        c.rect(0, y, SIZE, y + 4, TABLE_DARK, 0.5)
    for x in (150, 470, 800):
        c.rect(x, 716, x + 4, SIZE, TABLE_DARK, 0.35)

    # A hand-lettered sign. The cat has clearly rehearsed this.
    c.thick_line(700, 0, 745, 78, 5, INK)
    c.thick_line(955, 0, 925, 78, 5, INK)
    c.rounded_rect(648, 72, 992, 252, 18, INK)
    c.rounded_rect(660, 84, 980, 240, 14, CREAM)
    draw_text(c, "NEVER", 820, 102, 8, INK)
    draw_text(c, "HERE.", 820, 172, 8, INK)


def draw_spill(c):
    # The glossy evidence puddle, spreading across the foreground.
    c.ellipse(705, 930, 335, 88, COFFEE)
    c.ellipse(600, 905, 190, 58, COFFEE)
    c.ellipse(845, 950, 180, 55, COFFEE)
    c.ellipse(640, 905, 150, 30, COFFEE_LIGHT, 0.55)
    c.ellipse(830, 945, 95, 18, COFFEE_LIGHT, 0.45)
    c.ellipse(585, 895, 70, 12, (255, 240, 220), 0.35)
    c.ellipse(805, 935, 46, 8, (255, 240, 220), 0.30)
    # Splash droplets flung clear of the main puddle.
    for x, y, r in ((395, 960, 13), (450, 990, 9), (985, 875, 12),
                    (1010, 925, 8), (520, 845, 8), (950, 1000, 10),
                    (365, 915, 8)):
        c.ellipse(x, y, r, r * 0.72, COFFEE)



def draw_mug(c):
    # A foreground lobe of the puddle, in front of the cat's base,
    # so the spill stays big and glossy in the final composition.
    c.ellipse(825, 968, 250, 62, COFFEE)
    c.ellipse(800, 950, 130, 24, COFFEE_LIGHT, 0.5)
    c.ellipse(760, 942, 60, 10, (255, 240, 220), 0.3)
    # Mug handle first, so the body overlaps its roots.
    c.ring(918, 712, 78, 102, 30, MUG_DARK, angle=0.25)
    c.ring(918, 712, 78, 102, 12, MUG, angle=0.25)
    # The fallen mug itself: a fat red body tipped on its side.
    c.ellipse(795, 762, 198, 138, MUG, angle=-0.32)
    c.ellipse(795, 762, 198, 138, MUG_DARK, 0.0, angle=-0.32)
    c.ellipse(760, 720, 150, 88, (232, 92, 96), 0.55, angle=-0.32)
    # Open mouth facing the viewer, rim then dark coffee inside.
    c.ellipse(648, 712, 98, 128, CREAM, angle=-0.18)
    c.ellipse(648, 712, 80, 110, MUG_DARK, angle=-0.18)
    c.ellipse(652, 718, 66, 94, COFFEE, angle=-0.18)
    c.ellipse(630, 665, 26, 40, COFFEE_LIGHT, 0.7, angle=-0.18)
    c.ellipse(618, 648, 10, 18, (255, 240, 220), 0.5, angle=-0.18)
    # Last of the coffee still pouring out onto the table.
    c.polygon([(600, 790), (665, 800), (700, 905), (620, 905)], COFFEE)
    c.polygon([(622, 800), (645, 805), (665, 900), (640, 900)],
              COFFEE_LIGHT, 0.6)

    # The incriminating trail, drawn last so nothing can hide it:
    # lighter paw prints pressed into the glossy puddle, walking
    # away from the mug straight toward the very innocent cat.
    paw_print(c, 680, 940, 1.1, -0.55, COFFEE_LIGHT, 0.95)
    paw_print(c, 578, 900, 1.0, -0.95, COFFEE_LIGHT, 0.92)
    paw_print(c, 500, 945, 0.95, -0.45, COFFEE_LIGHT, 0.88)


def draw_cat(c):
    # Soft shadow grounding the sitter.
    c.ellipse(385, 925, 285, 62, (0, 0, 0), 0.28)

    # Tail curled neatly around the front -- the pose of a cat who
    # has definitely been sitting like this the whole time.
    c.arc(385, 868, 272, 86, 8, 172, 66, CAT_DEEP)
    c.arc(385, 868, 272, 86, 8, 172, 54, CAT)
    for deg in (28, 52, 128, 152):
        a = math.radians(deg)
        x = 385 + 272 * math.cos(a)
        y = 868 + 86 * math.sin(a)
        c.thick_line(x - 6, y - 24, x + 6, y + 24, 15, CAT_DEEP, 0.75)
    # Tail tip tucked in at the side, with a cream end.
    c.ellipse(128, 862, 44, 34, CAT, angle=0.5)
    c.ellipse(112, 850, 26, 20, CREAM, angle=0.5)

    # Haunches and upright body.
    c.ellipse(205, 800, 105, 150, CAT, angle=0.25)
    c.ellipse(565, 800, 105, 150, CAT, angle=-0.25)
    c.ellipse(385, 672, 232, 272, CAT)
    c.ellipse(385, 712, 138, 196, CREAM)          # chest bib
    # Faint tabby stripes on the shoulders.
    for x, y, ang in ((215, 585, 0.6), (205, 660, 0.5),
                      (555, 585, -0.6), (565, 660, -0.5)):
        c.ellipse(x, y, 42, 13, CAT_DEEP, 0.55, angle=ang)

    # Front legs pressed primly together, paws side by side.
    c.rounded_rect(312, 640, 372, 905, 28, CAT)
    c.rounded_rect(398, 640, 458, 905, 28, CAT)
    c.rect(378, 660, 392, 900, CAT_DEEP, 0.35)     # seam between legs
    c.ellipse(342, 905, 52, 34, CREAM)
    c.ellipse(428, 905, 52, 34, CREAM)
    for x in (324, 342, 360, 410, 428, 446):        # toe lines
        c.thick_line(x, 884, x, 916, 5, CAT_DEEP, 0.7)
    # ...except the right paw is still wet with coffee.
    c.ellipse(440, 898, 30, 20, COFFEE, 0.9, angle=-0.3)
    c.ellipse(418, 916, 18, 11, COFFEE, 0.9, angle=0.2)
    c.ellipse(458, 918, 12, 8, COFFEE, 0.85)

    # Ears, tall and alert.
    c.polygon([(222, 318), (252, 118), (372, 232)], CAT)
    c.polygon([(548, 318), (518, 118), (398, 232)], CAT)
    c.polygon([(252, 292), (272, 172), (338, 238)], PINK)
    c.polygon([(518, 292), (498, 172), (432, 238)], PINK)

    # Head: big, round, impossible to ignore.
    c.ellipse(385, 392, 218, 192, CAT)
    c.polygon([(185, 430), (128, 500), (205, 520)], CAT)   # cheek fluff
    c.polygon([(585, 430), (642, 500), (565, 520)], CAT)
    # Forehead tabby stripes.
    for x in (330, 385, 440):
        c.thick_line(x, 222, x + (x - 385) // 6, 272, 17, CAT_DEEP, 0.8)
    # Cream muzzle.
    c.ellipse(385, 486, 128, 82, CREAM)

    # Raised innocent brows.
    c.arc(298, 322, 58, 34, 195, 345, 11, CAT_DEEP)
    c.arc(472, 322, 58, 34, 195, 345, 11, CAT_DEEP)

    # Enormous wide eyes, glancing conspicuously AWAY from the mug.
    for cx in (298, 472):
        c.ellipse(cx, 392, 64, 76, (255, 255, 255))
        c.ellipse(cx - 22, 398, 35, 44, GREEN)
        c.ellipse(cx - 24, 400, 18, 30, INK)
        c.ellipse(cx - 36, 376, 11, 14, (255, 255, 255))
        c.ellipse(cx - 12, 420, 6, 8, (255, 255, 255), 0.9)
        c.arc(cx, 392, 64, 76, 180, 360, 7, INK, 0.85)   # upper lash line

    # Blush, tiny nose, and the smallest possible mouth.
    c.ellipse(232, 478, 42, 24, BLUSH, 0.5, angle=-0.2)
    c.ellipse(538, 478, 42, 24, BLUSH, 0.5, angle=0.2)
    c.polygon([(366, 458), (404, 458), (385, 480)], (226, 96, 110))
    c.arc(368, 484, 18, 14, 15, 165, 6, INK)
    c.arc(402, 484, 18, 14, 15, 165, 6, INK)

    # Whiskers, fanned wide with outrage at the very suggestion.
    for x0, y0, x1, y1 in ((300, 472, 150, 448), (298, 492, 148, 498),
                           (302, 512, 168, 548), (470, 472, 620, 448),
                           (472, 492, 622, 498), (468, 512, 602, 548)):
        c.thick_line(x0, y0, x1, y1, 5, (255, 250, 238), 0.85)

    # A small halo, tilted -- it slipped during... something.
    c.ring(398, 138, 104, 27, 15, GOLD, angle=-0.16)
    c.ring(398, 132, 104, 27, 6, (255, 236, 160), 0.9, angle=-0.16)


def render():
    c = Canvas(WALL)
    draw_room(c)
    draw_spill(c)      # puddle first, so the cat's wet paw stays visible
    draw_cat(c)
    draw_mug(c)        # mug in the foreground, overlapping the suspect
    return c.downsample()


def encode_png(rgb):
    """Encode raw RGB bytes as a PNG using only zlib + struct."""
    raw = bytearray()
    stride = SIZE * 3
    for y in range(SIZE):
        raw.append(0)                       # filter type: none
        raw.extend(rgb[y * stride:(y + 1) * stride])

    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "entry.png")
    with open(path, "wb") as fh:
        fh.write(encode_png(render()))


if __name__ == "__main__":
    main()
