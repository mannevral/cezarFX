"""Runs src/video.py for real: every GLES20 call it makes is forwarded to a WebGL
context in headless Chromium. Checks that each effect draws without GL errors,
changes the frame, leaves the app's GL state as it was and does not leak
textures. NOT checked: the phone's GPU driver, Chaquopy, Telegram itself.

usage: video_gl_test.py <outdir> <frame image>
"""
import base64, io, os, sys, types
from unittest.mock import MagicMock
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageChops, ImageStat
from playwright.sync_api import sync_playwright

JS = """
() => {
  const gl = document.createElement('canvas').getContext('webgl');
  const objects = [null];
  const keep = o => { objects.push(o); o.__id = objects.length - 1; return o.__id; };
  const id = o => o ? o.__id : 0;
  window.call = ([name, args]) => {
    const A = i => objects[args[i]] || null;
    switch (name) {
      case 'create': return keep(gl['create' + args[0]](...(args.length > 1 ? [args[1]] : [])));
      case 'bindTexture': gl.bindTexture(args[0], A(1)); return;
      case 'bindFramebuffer': gl.bindFramebuffer(args[0], A(1)); return;
      case 'bindBuffer': gl.bindBuffer(args[0], A(1)); return;
      case 'useProgram': gl.useProgram(A(0)); return;
      case 'deleteTexture': gl.deleteTexture(A(0)); return;
      case 'isFramebuffer': return gl.isFramebuffer(A(0));
      case 'shaderSource': gl.shaderSource(A(0), args[1]); return;
      case 'compileShader': gl.compileShader(A(0)); return;
      case 'shaderOk': return gl.getShaderParameter(A(0), gl.COMPILE_STATUS) ? 1 : 0;
      case 'shaderLog': return gl.getShaderInfoLog(A(0));
      case 'attachShader': gl.attachShader(A(0), A(1)); return;
      case 'bindAttribLocation': gl.bindAttribLocation(A(0), args[1], args[2]); return;
      case 'linkProgram': gl.linkProgram(A(0)); return;
      case 'programOk': return gl.getProgramParameter(A(0), gl.LINK_STATUS) ? 1 : 0;
      case 'programLog': return gl.getProgramInfoLog(A(0));
      case 'location': { const l = gl.getUniformLocation(A(0), args[1]); return l ? keep(l) : -1; }
      case 'uniform': if (args[0] >= 0) gl[args[1]](objects[args[0]], ...args.slice(2)); return;
      case 'framebufferTexture2D': gl.framebufferTexture2D(args[0], args[1], args[2], A(3), args[4]); return;
      case 'texImage': gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, args[0], args[1], 0, gl.RGBA, gl.UNSIGNED_BYTE, null); return;
      case 'quad': { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(args[0]), gl.STATIC_DRAW);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.bindBuffer(gl.ARRAY_BUFFER, null); return; }
      case 'get': {
        const v = gl.getParameter(args[0]);
        if (v === null) return [0, 0, 0, 0];
        if (typeof v === 'number') return [v, 0, 0, 0];
        if (v.length === 4) return Array.from(v);
        return [id(v), 0, 0, 0]; }
      default: return gl[name](...args);
    }
  };
  window.upload = async url => {
    const im = new Image(); im.src = url; await im.decode();
    const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
                          [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]])
      gl.texParameteri(gl.TEXTURE_2D, k, v);
    return keep(t);
  };
  window.read = ([t, w, h]) => {
    const f = gl.createFramebuffer(); const before = gl.getParameter(gl.FRAMEBUFFER_BINDING);
    gl.bindFramebuffer(gl.FRAMEBUFFER, f);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, objects[t], 0);
    const px = new Uint8Array(w * h * 4); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
    gl.bindFramebuffer(gl.FRAMEBUFFER, before); gl.deleteFramebuffer(f);
    let s = ''; for (let i = 0; i < px.length; i += 32768) s += String.fromCharCode(...px.subarray(i, i + 32768));
    return btoa(s);
  };
  window.constants = () => { const out = {}; for (const k in gl) if (typeof gl[k] === 'number') out[k] = gl[k]; return out; };
}
"""


class Floats:
    def __init__(self): self.values = []
    def order(self, *a): return self
    def asFloatBuffer(self): return self
    def put(self, v): self.values.append(float(v))
    def position(self, p): pass


class Gles:
    """android.opengl.GLES20 on top of the page."""

    def __init__(self, page):
        self.page = page
        for key, value in page.evaluate("constants()").items():
            setattr(self, "GL_" + key, value)

    def _c(self, name, *args):
        return self.page.evaluate("call", [name, list(args)])

    def __getattr__(self, name):
        if name.startswith("glUniform") and name.endswith("f"):
            return lambda loc, *v: self._c("uniform", loc, "uniform%df" % len(v), *v)
        if name.startswith("gl"):
            plain = name[2].lower() + name[3:]
            return lambda *a: self._c(plain, *a)
        raise AttributeError(name)

    def glUniform1i(self, loc, v): self._c("uniform", loc, "uniform1i", v)
    def glGenTextures(self, n, out, o): out[o] = self._c("create", "Texture")
    def glGenFramebuffers(self, n, out, o): out[o] = self._c("create", "Framebuffer")
    def glCreateShader(self, kind): return self._c("create", "Shader", kind)
    def glCreateProgram(self): return self._c("create", "Program")
    def glDeleteTextures(self, n, names, o): self._c("deleteTexture", names[o])
    def glGetShaderiv(self, s, p, out, o): out[o] = self._c("shaderOk", s)
    def glGetShaderInfoLog(self, s): return self._c("shaderLog", s)
    def glGetProgramiv(self, s, p, out, o): out[o] = self._c("programOk", s)
    def glGetProgramInfoLog(self, s): return self._c("programLog", s)
    def glGetUniformLocation(self, p, n): return self._c("location", p, n)
    def glTexImage2D(self, t, l, f, w, h, *rest): self._c("texImage", w, h)
    def glVertexAttribPointer(self, i, size, kind, norm, stride, buf): self._c("quad", buf.values)
    def glGetIntegerv(self, name, out, o):
        for i, v in enumerate(self._c("get", name)):
            out[o + i] = v


def main():
    out_dir, source_path = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    frame = Image.open(source_path).convert("RGB").resize((720, 900), Image.LANCZOS)
    buf = io.BytesIO(); frame.save(buf, "PNG")
    url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader",
                                          "--ignore-gpu-blocklist"])
        page = browser.new_page(); page.evaluate(JS)
        gles = Gles(page)
        classes = {"android.opengl.GLES20": gles}
        java = types.ModuleType("java")
        java.jclass = lambda name: classes.setdefault(name, MagicMock())
        java.jarray = lambda kind: (lambda n: [0] * n)
        java.jint, java.jfloat, java.cast = int, float, lambda c, o: o
        java.dynamic_proxy = lambda *a: object
        sys.modules["java"] = java
        classes["java.nio.ByteBuffer"] = types.SimpleNamespace(allocateDirect=lambda n: Floats())
        android = types.ModuleType("android_utils"); android.run_on_ui_thread = lambda f, d=0: f()
        sys.modules["android_utils"] = android
        hooks = types.ModuleType("hook_utils")
        hooks.get_private_field = lambda o, n: getattr(o, n)
        sys.modules["hook_utils"] = hooks
        import video, filters

        texture = page.evaluate("upload", url)
        scratch = [0]; gles.glGenFramebuffers(1, scratch, 0)

        def read(t):
            data = base64.b64decode(page.evaluate("read", [t, 720, 900]))
            return Image.frombytes("RGBA", (720, 900), data).convert("RGB")

        def state():
            values = {}
            def get(key):
                a = [0] * 4; gles.glGetIntegerv(getattr(gles, key), a, 0); return a
            for key in ("GL_VIEWPORT", "GL_FRAMEBUFFER_BINDING", "GL_ACTIVE_TEXTURE", "GL_CURRENT_PROGRAM"):
                values[key] = get(key)
            active = values["GL_ACTIVE_TEXTURE"][0]
            for unit in range(3):
                gles.glActiveTexture(gles.GL_TEXTURE0 + unit)
                values["unit%d" % unit] = get("GL_TEXTURE_BINDING_2D")[0]
            gles.glActiveTexture(active)
            return values

        logs = []
        hook = video.FrameHook(logs.append, logs.append)
        rows = {}
        shaders_object = types.SimpleNamespace(
            isVideo=True, getRenderBufferWidth=lambda: 720, getRenderBufferHeight=lambda: 900)
        renderer = None
        for profile in filters.all_profiles():
            if profile.id in filters.PHOTO_ONLY:
                continue
            rows[profile.id] = []
            for level in filters.INTENSITIES:
                effect_id = filters.effect_id(profile.id, level.key)
                current = page.evaluate("upload", url)
                shaders_object.getRenderTexture = lambda i, t=current: t
                shaders_object.delegate = types.SimpleNamespace(
                    getBlurAngle=lambda e=effect_id: float(video.CODE_BY_EFFECT[e]))
                param = types.SimpleNamespace(thisObject=shaders_object, getResult=lambda: False)
                video.System = types.SimpleNamespace(identityHashCode=id)
                gles.glViewport(3, 4, 555, 666)
                gles.glBindFramebuffer(gles.GL_FRAMEBUFFER, scratch[0])
                for unit in range(3):       # textures the "app" has bound
                    gles.glActiveTexture(gles.GL_TEXTURE0 + unit)
                    gles.glBindTexture(gles.GL_TEXTURE_2D, texture)
                before = state()
                gles.glGetError()
                hook.after_blur_pass(param)
                renderer = hook.renderers[id(shaders_object)]
                count = len(renderer.all)
                error = gles.glGetError()
                if logs:
                    failures.append(effect_id + ": " + str(logs[0])[:600]); logs.clear()
                if error:
                    failures.append("%s: GL error %s" % (effect_id, error))
                if state() != before:
                    failures.append("%s: GL state changed %s -> %s" % (effect_id, before, state()))
                result = read(current)
                diff = sum(ImageStat.Stat(ImageChops.difference(frame, result)).mean) / 3
                if diff < 1.5:
                    failures.append("%s: frame hardly changed (%.2f)" % (effect_id, diff))
                # following frames of the same effect must reuse the textures
                hook.after_blur_pass(param); hook.after_blur_pass(param)
                if len(renderer.all) != count:
                    failures.append("%s: textures grow %d -> %d" % (effect_id, count, len(renderer.all)))
                rows[profile.id].append((result, diff, count))
                gles.glDeleteTextures(1, [current], 0)
            print("%-24s changes %s   textures %s" % (profile.title,
                  " / ".join("%5.1f" % r[1] for r in rows[profile.id]),
                  "/".join(str(r[2]) for r in rows[profile.id])), flush=True)
        browser.close()
    sheet_ids = ["y2k", "vibe", "zeiss_t", "zeiss_planar", "cinestill800t", "cybershot"]
    sheet = Image.new("RGB", (4 * 368, len(sheet_ids) * 460), (20, 20, 20))
    for r, pid in enumerate(sheet_ids):
        for c, image in enumerate([frame] + [x[0] for x in rows[pid]]):
            sheet.paste(image.resize((360, 450), Image.LANCZOS), (c * 368, r * 460))
    sheet.save(os.path.join(out_dir, "video_frames.jpg"), quality=90)
    print("FAILURES:" if failures else "no failures", *failures[:20], sep="\n")
    sys.exit(1 if failures else 0)


main()
