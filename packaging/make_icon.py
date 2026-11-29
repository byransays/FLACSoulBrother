"""Draw the app icon: thick black sunglasses, tilted, on a dark blue squircle.

    python packaging/make_icon.py

Writes assets/icon.png (1024 px), assets/icon.ico (Windows) and
assets/icon.icns (macOS). Needs Pillow.
"""

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "assets"
S = 2048  # draw at 2x, then downsample for smooth edges
TOP = (22, 52, 120)      # dark blue, lighter at the top
BOTTOM = (6, 18, 52)     # deep navy at the bottom
TILT = 10                # degrees, counter-clockwise is positive


def squircle_mask(size, scale=0.9, n=5.0):
    """Superellipse |x|^n + |y|^n = 1, the iOS/macOS-style rounded square."""
    r = size * scale / 2
    c = size / 2
    pts = []
    for i in range(720):
        t = 2 * math.pi * i / 720
        ct, st = math.cos(t), math.sin(t)
        x = c + r * math.copysign(abs(ct) ** (2 / n), ct)
        y = c + r * math.copysign(abs(st) ** (2 / n), st)
        pts.append((x, y))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    return mask


def background(size):
    grad = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(grad)
    for y in range(size):
        t = y / (size - 1)
        d.line([(0, y), (size, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    # soft glow behind the glasses
    glow = Image.new("L", (size, size), 0)
    ImageDraw.Draw(glow).ellipse([size * 0.18, size * 0.2, size * 0.82, size * 0.75], fill=110)
    glow = glow.filter(ImageFilter.GaussianBlur(size * 0.1))
    grad = Image.composite(Image.new("RGB", (size, size), (60, 110, 200)), grad, glow)
    # faint lighter-blue waves sweeping across
    for y_mid, amp, thick, phase, alpha in ((0.70, 0.045, 0.075, 0.0, 70), (0.80, 0.04, 0.05, 1.3, 45)):
        grad = Image.composite(Image.new("RGB", (size, size), (90, 150, 235)), grad,
                               wave_mask(size, y_mid, amp, thick, phase, alpha))
    return grad


def wave_mask(size, y_mid, amp, thick, phase, alpha):
    """A soft band following one and a bit sine periods across the icon."""
    top, bottom = [], []
    for i in range(0, 201):
        x = size * i / 200
        y = size * (y_mid + amp * math.sin(2 * math.pi * 1.2 * i / 200 + phase))
        # thicker in the middle, tapering at the edges
        t = size * thick * (0.35 + 0.65 * math.sin(math.pi * i / 200))
        top.append((x, y - t / 2))
        bottom.append((x, y + t / 2))
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).polygon(top + bottom[::-1], fill=alpha)
    return m.filter(ImageFilter.GaussianBlur(size * 0.01))


def lens_mask(w, h):
    """A bold wayfarer-ish lens: flat wide top, rounded tapering bottom."""
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, w, h * 0.55], radius=h * 0.14, fill=255)
    d.ellipse([w * 0.04, -h * 0.25, w * 0.96, h], fill=255)
    return m


def sunglasses(size):
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    black = (8, 8, 10, 255)
    lw, lh = int(size * 0.27), int(size * 0.205)
    gap = int(size * 0.055)
    x0 = (size - (2 * lw + gap)) // 2
    y0 = int(size * 0.43)

    frame_pad = int(size * 0.03)  # thickness of the frame around each lens
    for i in range(2):
        x = x0 + i * (lw + gap)
        outer = lens_mask(lw + 2 * frame_pad, lh + 2 * frame_pad)
        layer.paste(Image.new("RGBA", outer.size, black), (x - frame_pad, y0 - frame_pad), outer)

    d = ImageDraw.Draw(layer)
    # thick brow bar across the top and the bridge between the lenses
    d.rounded_rectangle([x0 - frame_pad * 2, y0 - frame_pad * 1.6, x0 + 2 * lw + gap + frame_pad * 2,
                         y0 + frame_pad * 1.4], radius=frame_pad, fill=black)
    # temple stubs at the outer corners
    d.rounded_rectangle([x0 - frame_pad * 3.2, y0 - frame_pad * 1.2, x0 - frame_pad, y0 + frame_pad * 0.9],
                        radius=frame_pad // 2, fill=black)
    xr = x0 + 2 * lw + gap
    d.rounded_rectangle([xr + frame_pad, y0 - frame_pad * 1.2, xr + frame_pad * 3.2, y0 + frame_pad * 0.9],
                        radius=frame_pad // 2, fill=black)

    # glossy highlights on the lenses
    shine = Image.new("L", (size, size), 0)
    sd = ImageDraw.Draw(shine)
    for i in range(2):
        x = x0 + i * (lw + gap)
        sd.polygon([(x + lw * 0.18, y0 + lh * 0.95), (x + lw * 0.42, y0 + lh * 0.95),
                    (x + lw * 0.78, y0 + lh * 0.12), (x + lw * 0.56, y0 + lh * 0.12)], fill=34)
        sd.polygon([(x + lw * 0.50, y0 + lh * 0.95), (x + lw * 0.57, y0 + lh * 0.95),
                    (x + lw * 0.90, y0 + lh * 0.2), (x + lw * 0.83, y0 + lh * 0.2)], fill=22)
    lenses = Image.new("L", (size, size), 0)
    for i in range(2):
        lenses.paste(lens_mask(int(lw * 0.9), int(lh * 0.88)), (x0 + i * (lw + gap) + int(lw * 0.05), y0 + int(lh * 0.04)))
    shine = ImageChops.multiply(shine, lenses).filter(ImageFilter.GaussianBlur(size * 0.002))
    layer = Image.alpha_composite(layer, Image.merge("RGBA", (
        Image.new("L", (size, size), 255),) * 3 + (shine,)))
    return layer.rotate(TILT, resample=Image.BICUBIC, center=(size / 2, size * 0.5))


def make_icon(size=S):
    mask = squircle_mask(size)
    base = background(size).convert("RGBA")
    glasses = sunglasses(size)
    # drop shadow under the glasses
    shadow_alpha = glasses.split()[3].filter(ImageFilter.GaussianBlur(size * 0.018))
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow.putalpha(Image.eval(shadow_alpha, lambda v: v * 0.55))
    shadow = ImageChops.offset(shadow, 0, int(size * 0.025))
    art = Image.alpha_composite(Image.alpha_composite(base, shadow), glasses)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    icon.paste(art, (0, 0), mask)
    return icon.resize((1024, 1024), Image.LANCZOS)


def main():
    OUT.mkdir(exist_ok=True)
    icon = make_icon()
    icon.save(OUT / "icon.png")
    icon.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icon.save(OUT / "icon.icns")
    print("Wrote", ", ".join(p.name for p in sorted(OUT.glob("icon.*"))))


if __name__ == "__main__":
    main()
