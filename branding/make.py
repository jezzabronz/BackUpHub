"""Draws the logo and icons. Letters become outlines, so they look the same without the font installed."""
import os, subprocess
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

font = TTFont("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")
glyphs, cmap, EM = font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm
BLACK, WHITE, ORANGE = "#000", "#fff", "#f90"
STATIC, BRAND = "app/static", "custom_components/backuphub/brand"


def text(s, x, baseline, size, tight=0.0):
    """Returns (path data, left ink edge, right ink edge)."""
    k, pen, box = size / EM, SVGPathPen(glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip(".")), BoundsPen(glyphs)
    for c in s:
        g = glyphs[cmap[ord(c)]]
        for p in (pen, box):
            g.draw(TransformPen(p, (k, 0, 0, -k, x, baseline)))
        x += g.width * k - tight * size
    return pen.getCommands(), box.bounds[0], box.bounds[2]


def svg(w, h, body, label="BackUpHub"):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:g} {h:g}" role="img" aria-label="{label}">{body}</svg>\n'


def rect(x, y, w, h, r, fill):
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r:g}" fill="{fill}"/>'


def wordmark(plate):
    size, h, base, tight, pad = 72, 100, 75, 0.035, 11
    edge = 16 if plate else 0
    _, left, _ = text("BackUp", 0, base, size, tight)
    a, _, right = text("BackUp", edge - left, base, size, tight)
    box = round(right + 9)
    _, left, end = text("Hub", 0, base, size, tight)
    b, _, right = text("Hub", box + pad - left, base, size, tight)
    w = round(right + pad - box)
    total = box + w + (12 if plate else 0)
    return svg(total, h, (rect(0, 0, total, h, 14, BLACK) if plate else "") + f'<path fill="{WHITE}" d="{a}"/>'
               + rect(box, 11, w, 78, 9, ORANGE) + f'<path fill="{BLACK}" d="{b}"/>')


def icon(radius):
    """A white B, and a black H on an orange block. Two letters stay readable in a browser tab."""
    size, base = 58, 71
    _, l, r = text("B", 0, base, size)
    a, _, _ = text("B", 28 - (l + r) / 2, base, size)
    _, l, r = text("H", 0, base, size)
    b, _, _ = text("H", 71 - (l + r) / 2, base, size)
    return svg(100, 100, rect(0, 0, 100, 100, radius, BLACK) + rect(48, 22, 46, 56, 7, ORANGE)
               + f'<path fill="{WHITE}" d="{a}"/><path fill="{BLACK}" d="{b}"/>')


def png(source, out, *size):
    subprocess.run(["rsvg-convert", *size, source, "-o", out], check=True)
    subprocess.run(["optipng", "-quiet", "-o2", "-i1", out], check=True)


os.makedirs(BRAND, exist_ok=True)
files = {"logo.svg": wordmark(True), "wordmark.svg": wordmark(False), "icon.svg": icon(20)}
for name, data in files.items():
    with open(f"{STATIC}/{name}", "w") as f:
        f.write(data)
with open("/tmp/square.svg", "w") as f:  # phones round the corners themselves
    f.write(icon(0))
for px, name in ((256, "icon"), (512, "icon@2x")):
    png(f"{STATIC}/icon.svg", f"{BRAND}/{name}.png", "-w", str(px))
for px, name in ((256, "logo"), (512, "logo@2x")):
    png(f"{STATIC}/logo.svg", f"{BRAND}/{name}.png", "-h", str(px))
for px in (180, 192, 512):
    png("/tmp/square.svg", f"{STATIC}/icon-{px}.png", "-w", str(px))
for px in (16, 32, 48):
    subprocess.run(["rsvg-convert", "-w", str(px), f"{STATIC}/icon.svg", "-o", f"/tmp/{px}.png"], check=True)
subprocess.run(["icotool", "-c", "-o", f"{STATIC}/favicon.ico", "/tmp/16.png", "/tmp/32.png", "/tmp/48.png"], check=True)
