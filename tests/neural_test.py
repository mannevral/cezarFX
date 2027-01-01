"""Runs src/neural.py for real: its GLES30 calls are forwarded to a WebGL2 context
in headless Chromium (software rendering), and the pictures are compared with a
separate numpy implementation of the network that reads the original .pth.
NOT checked: the phone's GPU driver and speed, Chaquopy, Telegram.

usage: neural_test.py <model.pth> <picture> <outdir>
"""
import base64, io, os, sys, time, types
from unittest.mock import MagicMock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "tools")]
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

JS = """
() => {
  const gl = document.createElement('canvas').getContext('webgl2');
  if (!gl.getExtension('EXT_color_buffer_float')) throw new Error('no float render targets');
  const objects = [null];
  const keep = o => { objects.push(o); return objects.length - 1; };
  const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  window.constants = () => { const out = {}; for (const k in gl) if (typeof gl[k] === 'number') out[k] = gl[k]; return out; };
  window.call = ([name, a]) => {
    const O = i => objects[a[i]] || null;
    switch (name) {
      case 'create': return keep(gl['create' + a[0]](...a.slice(1)));
      case 'shaderSource': gl.shaderSource(O(0), a[1]); return;
      case 'compileShader': gl.compileShader(O(0)); return;
      case 'shaderOk': return gl.getShaderParameter(O(0), gl.COMPILE_STATUS) ? 1 : 0;
      case 'shaderLog': return gl.getShaderInfoLog(O(0));
      case 'attachShader': gl.attachShader(O(0), O(1)); return;
      case 'linkProgram': gl.linkProgram(O(0)); return;
      case 'programOk': return gl.getProgramParameter(O(0), gl.LINK_STATUS) ? 1 : 0;
      case 'programLog': return gl.getProgramInfoLog(O(0));
      case 'useProgram': gl.useProgram(O(0)); return;
      case 'blockIndex': return gl.getUniformBlockIndex(O(0), a[1]);
      case 'blockBinding': gl.uniformBlockBinding(O(0), a[1], a[2]); return;
      case 'location': { const l = gl.getUniformLocation(O(0), a[1]); return l ? keep(l) : 0; }
      case 'uniform': gl[a[1]](O(0), ...a.slice(2)); return;
      case 'bindTexture': gl.bindTexture(a[0], O(1)); return;
      case 'bindFramebuffer': gl.bindFramebuffer(a[0], O(1)); return;
      case 'bindBuffer': gl.bindBuffer(a[0], O(1)); return;
      case 'bindBufferRange': gl.bindBufferRange(a[0], a[1], O(2), a[3], a[4]); return;
      case 'bufferData': gl.bufferData(a[0], bytes(a[1]), a[2]); return;
      case 'framebufferTextureLayer': gl.framebufferTextureLayer(a[0], a[1], O(2), a[3], a[4]); return;
      case 'framebufferTexture2D': gl.framebufferTexture2D(a[0], a[1], a[2], O(3), a[4]); return;
      case 'drawBuffers': gl.drawBuffers(a[0]); return;
      case 'quad': { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(a[0]), gl.STATIC_DRAW);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); return; }
      case 'upload': gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, a[0], a[1], 0, gl.RGBA, gl.UNSIGNED_BYTE, bytes(a[2])); return;
      case 'read': { const px = new Uint8Array(a[0] * a[1] * 4);
        gl.readPixels(0, 0, a[0], a[1], gl.RGBA, gl.UNSIGNED_BYTE, px);
        let s = ''; for (let i = 0; i < px.length; i += 32768) s += String.fromCharCode(...px.subarray(i, i + 32768));
        return btoa(s); }
      default: return gl[name](...a);
    }
  };
}
"""


class Buffer:
    def __init__(self, size):
        self.data, self.at, self.floats = bytearray(size), 0, []
    def order(self, *_): return self
    def asFloatBuffer(self): return self
    def put(self, v): self.floats.append(float(v))
    def position(self, p): self.at = p
    def hasRemaining(self): return self.at < len(self.data)


class Stream:
    def __init__(self, path): self.handle = open(path, "rb")
    def getChannel(self): return self
    def read(self, buffer):
        chunk = self.handle.read(1 << 20)
        buffer.data[buffer.at:buffer.at + len(chunk)] = chunk
        buffer.at += len(chunk)
        return len(chunk) or -1
    def close(self): self.handle.close()


class Bmp:
    def __init__(self, image): self.image = image.convert("RGBA")
    def getWidth(self): return self.image.width
    def getHeight(self): return self.image.height
    def equals(self, other): return other is self
    def recycle(self): self.image = None
    def isRecycled(self): return self.image is None
    def copyPixelsFromBuffer(self, buffer):
        self.image = Image.frombytes("RGBA", self.image.size, bytes(buffer.data))
    @staticmethod
    def createBitmap(*a):
        if isinstance(a[0], Bmp):
            source, x, y, w, h = a
            return Bmp(source.image.crop((x, y, x + w, y + h)))
        return Bmp(Image.new("RGBA", (a[0], a[1])))


class Canvas:
    def __init__(self, bitmap): self.bitmap = bitmap
    def drawBitmap(self, part, x, y, paint): self.bitmap.image.paste(part.image, (int(x), int(y)))


class Gles:
    def __init__(self, page):
        self.page, self.draws = page, 0
        for key, value in page.evaluate("constants()").items():
            setattr(self, "GL_" + key, value)

    def _c(self, name, *args):
        return self.page.evaluate("call", [name, list(args)])

    def __getattr__(self, name):
        if not name.startswith("gl"):
            raise AttributeError(name)
        plain = name[2].lower() + name[3:]
        return lambda *a: self._c(plain, *a)

    def glGenTextures(self, n, out, o): self._gen("Texture", n, out, o)
    def glGenBuffers(self, n, out, o): self._gen("Buffer", n, out, o)
    def glGenFramebuffers(self, n, out, o): self._gen("Framebuffer", n, out, o)
    def _gen(self, kind, n, out, o):
        for i in range(n):
            out[o + i] = self._c("create", kind)
    def glCreateShader(self, kind): return self._c("create", "Shader", kind)
    def glCreateProgram(self): return self._c("create", "Program")
    def glGetShaderiv(self, s, p, out, o): out[o] = self._c("shaderOk", s)
    def glGetShaderInfoLog(self, s): return self._c("shaderLog", s)
    def glGetProgramiv(self, s, p, out, o): out[o] = self._c("programOk", s)
    def glGetProgramInfoLog(self, s): return self._c("programLog", s)
    def glGetUniformLocation(self, p, n): return self._c("location", p, n)
    def glGetUniformBlockIndex(self, p, n): return self._c("blockIndex", p, n)
    def glUniformBlockBinding(self, p, i, b): self._c("blockBinding", p, i, b)
    def glUniform1i(self, loc, v): self._c("uniform", loc, "uniform1i", v)
    def glUniform2i(self, loc, a, b): self._c("uniform", loc, "uniform2i", a, b)
    def glUniform2f(self, loc, a, b): self._c("uniform", loc, "uniform2f", a, b)
    def glDrawBuffers(self, n, bufs, o): self._c("drawBuffers", list(bufs[o:o + n]))
    def glBufferData(self, target, size, buffer, usage):
        self._c("bufferData", target, base64.b64encode(bytes(buffer.data)).decode(), usage)
    def glVertexAttribPointer(self, i, size, kind, norm, stride, buffer): self._c("quad", buffer.floats)
    def glDrawArrays(self, *a):
        self.draws += 1
        self._c("drawArrays", *a)
    def glReadPixels(self, x, y, w, h, f, t, buffer):
        buffer.data[:] = base64.b64decode(self._c("read", w, h))


def reference(net, image):
    """The model in numpy, straight from srvgg_arch.py. -> float [4h, 4w, 3]"""
    x = np.asarray(image.convert("RGB"), np.float32).transpose(2, 0, 1) / 255.0
    out = x
    for weight, bias, slope in net:
        padded = np.pad(out, ((0, 0), (1, 1), (1, 1)))
        result = np.empty((weight.shape[0],) + out.shape[1:], np.float32)
        for row in range(0, out.shape[1], 16):      # strips keep the memory small
            view = sliding_window_view(padded[:, row:row + 18, :], (3, 3), axis=(1, 2))
            result[:, row:row + view.shape[1]] = np.tensordot(
                weight, view, axes=([1, 2, 3], [0, 3, 4])).astype(np.float32)
        result += bias[:, None, None]
        if slope is not None:
            result = np.maximum(result, 0) + slope[:, None, None] * np.minimum(result, 0)
        out = result
    c, h, w = out.shape
    shuffled = out.reshape(3, 4, 4, h, w).transpose(0, 3, 1, 4, 2).reshape(3, h * 4, w * 4)
    shuffled = shuffled + x.repeat(4, axis=1).repeat(4, axis=2)
    return np.clip(shuffled.transpose(1, 2, 0), 0, 1)


def difference(bitmap, expected):
    got = np.asarray(bitmap.image.convert("RGB"), np.float32)
    delta = np.abs(got - np.rint(expected * 255))
    return delta.mean(), int(delta.max())


def main():
    model, picture, out_dir = sys.argv[1:4]
    os.makedirs(out_dir, exist_ok=True)
    import convert_weights
    net = convert_weights.layers(convert_weights.load_state(model))
    failures = []
    with open(os.path.join(ROOT, "src", "realesr_x4v3.bin"), "rb") as packed:
        if packed.read() != convert_weights.pack(net):
            failures.append("weight file in src/ does not match the model")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader",
                                          "--ignore-gpu-blocklist"])
        page = browser.new_page(); page.set_default_timeout(0); page.evaluate(JS)
        gles = Gles(page)
        egl = MagicMock()
        egl.eglChooseConfig.side_effect = lambda *a: a[6].__setitem__(0, 1) or True

        def upload(target, level, bitmap, border):
            gles._c("upload", bitmap.getWidth(), bitmap.getHeight(),
                    base64.b64encode(bitmap.image.tobytes()).decode())

        classes = {"android.opengl.GLES30": gles, "android.opengl.EGL14": egl,
                   "android.opengl.GLUtils": types.SimpleNamespace(texImage2D=upload),
                   "android.graphics.Bitmap": Bmp, "android.graphics.Canvas": Canvas,
                   "java.nio.ByteBuffer": types.SimpleNamespace(allocateDirect=Buffer),
                   "java.io.FileInputStream": Stream}
        java = types.ModuleType("java")
        java.jclass = lambda name: classes.setdefault(name, MagicMock())
        java.jarray = lambda kind: (lambda n: [0] * n)
        java.jint, java.jfloat = int, float
        sys.modules["java"] = java
        import neural

        full = Image.open(picture).convert("RGB")
        x, y = int(full.width * 0.3), int(full.height * 0.25)
        small = full.crop((x, y, x + 96, y + 80))
        expected = reference(net, small)

        def run(tile, pad, size, image=small):
            neural.TILE, neural.PAD = tile, pad
            steps = []
            started = time.time()
            result = neural.upscale(Bmp(image), size[0], size[1],
                                    lambda done, total: steps.append((done, total)))
            return result, len(steps), time.time() - started

        def check(label, bitmap, target, mean_limit, max_limit):
            mean, worst = difference(bitmap, target)
            print("%-44s mean %.3f  max %3d  (of 255)" % (label, mean, worst), flush=True)
            if mean > mean_limit or worst > max_limit:
                failures.append("%s: mean %.3f max %d" % (label, mean, worst))

        whole, count, _ = run(128, 16, (384, 320))
        check("one piece against numpy", whole, expected, 0.6, 4)
        tiled, count, _ = run(64, 16, (384, 320))
        check("%d tiles against numpy (seams)" % count, tiled, expected, 1.0, 40)
        half, count, _ = run(64, 16, (192, 160))
        boxed = expected.reshape(160, 2, 192, 2, 3).mean(axis=(1, 3))
        check("tiles, output 2x (4x then averaged)", half, boxed, 1.0, 30)

        # the other fallback: one group per draw call
        neural.OUTPUTS_PER_DRAW = (1,)
        single, _, _ = run(128, 16, (384, 320))
        check("one output per draw against numpy", single, expected, 0.6, 4)
        neural.OUTPUTS_PER_DRAW = (2, 1)

        try:
            neural.upscale(Bmp(small), 384, 320, lambda done, total: False)
            failures.append("cancel ignored")
        except neural.Cancelled:
            print("cancel: ok")

        # a picture to look at, with the sizes the phone will use
        copy = full.resize((full.width // 2, full.height // 2), Image.LANCZOS)
        buf = io.BytesIO(); copy.save(buf, "JPEG", quality=60)
        copy = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
        copy.thumbnail((320, 320), Image.LANCZOS)
        size = (copy.width * 4, copy.height * 4)
        result, count, seconds = run(192, 16, size, copy)
        print("example %s -> %s: %d tiles, %.0f s of software rendering" % (copy.size, size, count, seconds))
        result.image.convert("RGB").save(os.path.join(out_dir, "neural.png"))
        copy.save(os.path.join(out_dir, "input.png"))
        browser.close()
    print("FAILURES:" if failures else "no failures", *failures, sep="\n")
    sys.exit(1 if failures else 0)


main()
