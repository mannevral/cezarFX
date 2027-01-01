# synthetic night street: lamps, windows, a white object, saturated patches
import sys
from PIL import Image, ImageDraw, ImageFilter
w, h = 1200, 1500
im = Image.new("RGB", (w, h), (14, 18, 30)); d = ImageDraw.Draw(im)
for y in range(h):
    d.line([(0, y), (w, y)], fill=(12 + y * 30 // h, 16 + y * 26 // h, 30 + y * 18 // h))
d.rectangle([60, 300, 520, 1100], fill=(52, 48, 46))
for r in range(6):
    for c in range(4):
        d.rectangle([95 + c * 105, 350 + r * 110, 165 + c * 105, 420 + r * 110],
                    fill=(255, 226, 150) if (r * 3 + c) % 4 else (40, 52, 70))
glow = Image.new("RGB", (w, h)); g = ImageDraw.Draw(glow)
g.ellipse([820, 200, 1020, 400], fill=(255, 240, 200))
im = Image.fromarray(__import__("numpy").maximum(__import__("numpy").asarray(im), __import__("numpy").asarray(glow.filter(ImageFilter.GaussianBlur(40)))))
d = ImageDraw.Draw(im)
d.rectangle([912, 340, 928, 1200], fill=(70, 70, 76)); d.ellipse([870, 250, 970, 350], fill=(255, 250, 230))
d.rectangle([620, 900, 860, 1190], fill=(232, 232, 232))
d.ellipse([140, 1220, 330, 1410], fill=(200, 40, 40)); d.ellipse([380, 1220, 570, 1410], fill=(40, 150, 60))
d.text((640, 930), "CEZAR", fill=(10, 10, 10), font=__import__("PIL.ImageFont", fromlist=["x"]).load_default(size=60))
im.save(sys.argv[1], quality=95)
