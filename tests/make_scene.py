# synthetic outdoor scene: sky, foliage, skin-tone faces, colour chips, grey ramp, lamps
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
w, h = 1200, 1500
rng = np.random.default_rng(3)
a = np.zeros((h, w, 3), np.float32)
t = np.linspace(0, 1, 700)[:, None]
a[:700] = (np.array([70, 130, 215]) * (1 - t) + np.array([200, 222, 245]) * t)[:, None, :]
a[700:] = [92, 150, 52]
a[700:] += rng.normal(0, 16, (h - 700, w, 1))
im = Image.fromarray(a.clip(0, 255).astype(np.uint8)); d = ImageDraw.Draw(im)
for _ in range(900):
    x, y = rng.integers(0, w), rng.integers(560, 820); r = rng.integers(12, 34)
    d.ellipse([x - r, y - r, x + r, y + r], fill=(int(40 + rng.integers(40)), int(95 + rng.integers(70)), 40))
for cx, tone in ((330, (232, 190, 160)), (640, (176, 122, 90))):
    d.rectangle([cx - 130, 1000, cx + 130, 1300], fill=(40, 44, 60) if cx < 500 else (196, 52, 48))
    d.ellipse([cx - 90, 790, cx + 90, 1020], fill=tone)
    d.ellipse([cx - 50, 880, cx - 25, 900], fill=(50, 35, 30)); d.ellipse([cx + 25, 880, cx + 50, 900], fill=(50, 35, 30))
    d.arc([cx - 40, 920, cx + 40, 975], 20, 160, fill=(150, 70, 70), width=8)
d.rectangle([850, 850, 1130, 1250], fill=(236, 234, 228))
for i, c in enumerate([(220, 40, 40), (240, 160, 30), (245, 220, 50), (50, 170, 80), (40, 180, 200), (45, 80, 200), (150, 60, 180), (230, 100, 160)]):
    d.rectangle([60 + i * 135, 1340, 175 + i * 135, 1420], fill=c)
for i in range(24):
    v = int(i * 255 / 23); d.rectangle([60 + i * 45, 1430, 105 + i * 45, 1485], fill=(v, v, v))
glow = Image.new("RGB", (w, h)); g = ImageDraw.Draw(glow); g.ellipse([860, 120, 1080, 340], fill=(255, 236, 180))
im = Image.fromarray(np.maximum(np.asarray(im), np.asarray(glow.filter(ImageFilter.GaussianBlur(30)))))
ImageDraw.Draw(im).ellipse([920, 180, 1020, 280], fill=(255, 253, 240))
im.save(sys.argv[1], quality=95)
