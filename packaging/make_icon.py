"""Draw the app icon and write leafpress.ico, leafpress.icns and leafpress.png.

Needs Pillow (only to regenerate the icons; the app does not use it):
    pip install pillow && python packaging/make_icon.py
"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
INDIGO, WHITE = (67, 56, 202, 255), (255, 255, 255, 255)
FOLD, GREEN = (199, 196, 240, 255), (34, 160, 90, 255)


def draw(size: int = 1024) -> Image.Image:
    s = size / 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([64 * s, 64 * s, 960 * s, 960 * s], radius=220 * s, fill=INDIGO)
    # a page with a folded top-right corner
    left, top, right, bottom, fold = 262, 170, 762, 854, 150
    d.polygon([(left * s, top * s), ((right - fold) * s, top * s), (right * s, (top + fold) * s),
               (right * s, bottom * s), (left * s, bottom * s)], fill=WHITE)
    d.polygon([((right - fold) * s, top * s), ((right - fold) * s, (top + fold) * s),
               (right * s, (top + fold) * s)], fill=FOLD)
    # a leaf on the page: the overlap of two circles, pointing up and to the right
    cx, cy, off, r = 512, 600, 100, 240
    leaf = Image.new("L", (size, size), 0)
    ImageDraw.Draw(leaf).ellipse([(cx - off - r) * s, (cy - off - r) * s, (cx - off + r) * s, (cy - off + r) * s], fill=255)
    cut = Image.new("L", (size, size), 0)
    ImageDraw.Draw(cut).ellipse([(cx + off - r) * s, (cy + off - r) * s, (cx + off + r) * s, (cy + off + r) * s], fill=255)
    leaf = Image.composite(leaf, Image.new("L", (size, size), 0), cut)
    img.paste(Image.new("RGBA", (size, size), GREEN), (0, 0), leaf)
    tip = 137  # half the leaf's length along each axis
    d.line([((cx - tip - 50) * s, (cy + tip + 50) * s), ((cx - tip + 10) * s, (cy + tip - 10) * s)],
           fill=GREEN, width=int(26 * s))  # stem
    d.line([((cx - tip + 40) * s, (cy + tip - 40) * s), ((cx + tip - 40) * s, (cy - tip + 40) * s)],
           fill=WHITE, width=int(18 * s))  # midrib
    return img


if __name__ == "__main__":
    big = draw(1024)
    big.save(os.path.join(HERE, "leafpress.png"))
    big.save(os.path.join(HERE, "leafpress.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(os.path.join(HERE, "leafpress.icns"))
    print("icons written")
