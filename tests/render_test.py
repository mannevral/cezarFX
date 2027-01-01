"""Runs the plugin's own effects.py + shaders.py: PIL for bitmap/JPEG steps,
WebGL 1 (GLSL ES 1.00) in headless Chromium for the shader passes."""
import base64, io, sys, os
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import effects, shaders

JS = """async ([vs, fs, images, uniforms, w, h]) => {
  const cv = document.createElement('canvas'); const gl = cv.getContext('webgl');
  const sh = (t, s) => { const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o);
    if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o)); return o; };
  const p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
  gl.bindAttribLocation(p, 0, 'aPos'); gl.linkProgram(p); gl.useProgram(p);
  const tex = () => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR],[gl.TEXTURE_MAG_FILTER, gl.LINEAR],[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v); return t; };
  const target = tex(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
  const fb = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, target, 0);
  for (let i = 0; i < images.length; i++) {
    const [data, iw, ih] = images[i]; const raw = Uint8Array.from(atob(data), c => c.charCodeAt(0));
    gl.activeTexture(gl.TEXTURE0 + i); tex(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, iw, ih, 0, gl.RGBA, gl.UNSIGNED_BYTE, raw);
    gl.uniform1i(gl.getUniformLocation(p, ['uImage','uGlow','uHigh'][i]), i); }
  for (const [n, v] of Object.entries(uniforms)) gl['uniform' + v.length + 'f'](gl.getUniformLocation(p, n), ...v);
  const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,1,-1,-1,1,1,1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.viewport(0, 0, w, h); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  const out = new Uint8Array(w * h * 4); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, out);
  if (gl.getError()) throw new Error('gl error');
  gl.getExtension('WEBGL_lose_context')?.loseContext();
  let s = ''; for (let i = 0; i < out.length; i += 32768) s += String.fromCharCode.apply(null, out.subarray(i, i + 32768));
  return btoa(s); }"""


class DesktopBackend:
    def __init__(self, page): self.page = page; self.live = 0
    def size(self, im): return im.size
    def _new(self, im): self.live += 1; return im
    def resize(self, im, w, h, smooth):
        return self._new(im.resize((w, h), Image.BILINEAR if smooth else Image.NEAREST))
    def jpeg(self, im, q):
        buf = io.BytesIO(); im.convert("RGB").save(buf, "JPEG", quality=q); buf.seek(0)
        return self._new(Image.open(buf).convert("RGB"))
    def release(self, im): self.live -= 1
    def shade(self, fs, images, uniforms, w, h):
        packed = [(base64.b64encode(i.convert("RGBA").tobytes()).decode(), *i.size) for i in images]
        data = self.page.evaluate(JS, [shaders.VERTEX, fs, packed, uniforms, w, h])
        return self._new(Image.frombytes("RGBA", (w, h), base64.b64decode(data)).convert("RGB"))


def stats(a, b):
    a = np.asarray(a.resize(b.size), float); b = np.asarray(b, float)
    return np.abs(a - b).mean(), a.reshape(-1, 3).mean(0), b.reshape(-1, 3).mean(0)


def label(sheet_draw, x, y, text, size=24):
    sheet_draw.text((x, y), text, fill="white", font=ImageFont.load_default(size=size))


def launch(p):
    br = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader",
                                 "--ignore-gpu-blocklist"])
    return br, br.new_page()


if __name__ == "__main__":
    import filters
    out_dir = sys.argv[1]; inputs = sys.argv[2:]
    os.makedirs(out_dir, exist_ok=True)
    failures = []
    with sync_playwright() as p:
        br, page = launch(p)
        for path in inputs:
            name = os.path.splitext(os.path.basename(path))[0]
            src = Image.open(path).convert("RGB")
            rows = []
            for prof in filters.all_profiles():
                if prof.engine == "neural":     # neural_test.py covers it
                    continue
                images = []
                for level in filters.INTENSITIES:
                    be = DesktopBackend(page)
                    res = effects.run(filters.effect_id(prof.id, level.key), be, src)
                    res.save(f"{out_dir}/{name}__{prof.id}_{level.key}.jpg", quality=95)
                    diff = stats(src, res)[0]
                    if be.live != 1:
                        failures.append(f"{name} {prof.id} {level.key}: leaked {be.live - 1}")
                    # the upscale has to stay close to the source: check its size instead
                    restores = prof.id in filters.PHOTO_ONLY
                    if restores and res.size != effects.upscale_size(*src.size):
                        failures.append(f"{name} {prof.id} {level.key}: wrong size {res.size}")
                    if diff < 1.5 and not restores:
                        failures.append(f"{name} {prof.id} {level.key}: hardly changes pixels ({diff:.2f})")
                    images.append((res, diff))
                steps = [stats(images[i][0], images[i + 1][0])[0] for i in range(2)]
                if min(steps) < 1.0 and prof.id not in filters.PHOTO_ONLY:
                    failures.append(f"{name} {prof.id}: levels look alike {steps}")
                print(f"{name:9s} {prof.title:24s} vs original: " + " / ".join(f"{d:5.1f}" for _, d in images)
                      + "   between levels: " + " / ".join(f"{d:4.1f}" for d in steps))
                rows.append((prof, [i for i, _ in images]))
            # contact sheets, one per menu section
            h = 360; tw = round(src.width * h / src.height)
            sections = [("original_effects", [filters.Y2K, filters.VIBE])] + [
                (c.id, list(c.profiles)) for c in filters.MAIN_MENU if isinstance(c, filters.FilterCategory)]
            by_id = {prof.id: images for prof, images in rows}
            for section, profs in sections:
                sheet = Image.new("RGB", (tw * 4 + 24, len(profs) * (h + 40)), (20, 20, 20))
                d = ImageDraw.Draw(sheet)
                for r, prof in enumerate(profs):
                    y = r * (h + 40)
                    titles = ["original", "I  SOFT", "II  CLASSIC", "III  EXTREME"]
                    for col, im in enumerate([src] + by_id[prof.id]):
                        x = col * (tw + 8)
                        sheet.paste(im.resize((tw, h), Image.LANCZOS), (x, y + 36))
                        label(d, x + 6, y + 6, prof.title if col == 0 else titles[col], 22)
                sheet.save(f"{out_dir}/{name}_{section}.jpg", quality=90)
        br.close()
    print("variants per photo:", len(filters.PROFILES) * 3)
    print("FAILURES:" if failures else "no failures", *failures, sep="\n")
