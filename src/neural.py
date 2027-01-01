"""Real-ESRGAN general x4v3 (SRVGGNetCompact, 1.2M weights) on the phone's GPU.

The network is evaluated by OpenGL ES 3.0 fragment shaders: 64 feature maps
live in a 16-layer half float texture array, every convolution is a few draw
calls, weights come from uniform buffers filled straight from the weight file.
No libraries, no network access. Model: (c) Xintao Wang, BSD-3-Clause, see
REALESRGAN_LICENSE.txt.

Everything here runs on one worker thread with its own EGL context.
"""

import math
import os

from java import jarray, jclass, jfloat, jint

EGL14 = jclass("android.opengl.EGL14")
EGLConfig = jclass("android.opengl.EGLConfig")
GLES30 = jclass("android.opengl.GLES30")
GLUtils = jclass("android.opengl.GLUtils")
Bitmap = jclass("android.graphics.Bitmap")
BitmapConfig = jclass("android.graphics.Bitmap$Config")
Canvas = jclass("android.graphics.Canvas")
ByteBuffer = jclass("java.nio.ByteBuffer")
ByteOrder = jclass("java.nio.ByteOrder")
FileInputStream = jclass("java.io.FileInputStream")

WEIGHTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "realesr_x4v3.bin")
LAYERS = 34
FEATURE_GROUPS = 16         # 64 channels in RGBA texels
OUTPUT_GROUPS = 12          # 48 channels = RGB x 4 x 4
STRIDE = 9472               # bytes per uniform block in the weight file
EGL_OPENGL_ES3_BIT = 0x40
# the picture is processed in square pieces; PAD pixels around each are thrown away
TILE = 192
PAD = 16
# groups of four channels written by one draw call, with a fallback
OUTPUTS_PER_DRAW = (2, 1)


class Cancelled(Exception):
    pass


VERTEX = """#version 300 es
layout(location = 0) in vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }
"""

_HEAD = """#version 300 es
precision highp float;
precision highp int;
precision highp sampler2D;
precision highp sampler2DArray;
"""


def convolution_shader(first, count):
    """3x3 convolution + PReLU writing count*4 channels."""
    matrices = 9 if first else 9 * FEATURE_GROUPS
    lines = [_HEAD, "uniform ivec2 uSize;"]
    lines.append("uniform sampler2D uInput;" if first else "uniform sampler2DArray uFeatures;")
    for i in range(count):
        lines.append("layout(std140) uniform Block%d { mat4 w%d[%d]; vec4 bias%d; vec4 slope%d; };"
                     % (i, i, matrices, i, i))
        lines.append("layout(location = %d) out vec4 out%d;" % (i, i))
    lines.append("void main() {")
    lines.append("    ivec2 p = ivec2(gl_FragCoord.xy);")
    lines += ["    vec4 sum%d = bias%d;" % (i, i) for i in range(count)]
    lines.append("    for (int tap = 0; tap < 9; tap++) {")
    lines.append("        ivec2 q = p + ivec2(tap % 3 - 1, tap / 3 - 1);")
    # zero padding, as in the original model
    lines.append("        if (q.x < 0 || q.y < 0 || q.x >= uSize.x || q.y >= uSize.y) continue;")
    if first:
        lines.append("        vec4 x = vec4(texelFetch(uInput, q, 0).rgb, 0.0);")
        lines += ["        sum%d += w%d[tap] * x;" % (i, i) for i in range(count)]
    else:
        lines.append("        for (int k = 0; k < %d; k++) {" % FEATURE_GROUPS)
        lines.append("            vec4 x = texelFetch(uFeatures, ivec3(q, k), 0);")
        lines += ["            sum%d += w%d[k * 9 + tap] * x;" % (i, i) for i in range(count)]
        lines.append("        }")
    lines.append("    }")
    lines += ["    out%d = max(sum%d, 0.0) + slope%d * min(sum%d, 0.0);" % (i, i, i, i)
              for i in range(count)]
    lines.append("}")
    return "\n".join(lines) + "\n"


# Pixel shuffle, plus the nearest-neighbour input the network adds its detail to,
# plus area filtering when the wanted picture is smaller than 4x.
ASSEMBLE = _HEAD + """
uniform sampler2D uInput;
uniform sampler2DArray uFeatures;
uniform ivec2 uSize;        /* this piece of the input */
uniform ivec2 uTileAt;      /* where it lies in the whole input */
uniform ivec2 uOutAt;       /* where the drawn rectangle lies in the output */
uniform vec2 uScale;        /* 4x pixels per output pixel */
uniform int uSamples;
out vec4 color;

vec3 large(ivec2 h) {
    h = clamp(h - uTileAt * 4, ivec2(0), uSize * 4 - 1);
    ivec2 low = h / 4;
    ivec2 sub = h - low * 4;
    vec3 detail = vec3(texelFetch(uFeatures, ivec3(low, sub.y), 0)[sub.x],
                       texelFetch(uFeatures, ivec3(low, 4 + sub.y), 0)[sub.x],
                       texelFetch(uFeatures, ivec3(low, 8 + sub.y), 0)[sub.x]);
    return clamp(texelFetch(uInput, low, 0).rgb + detail, 0.0, 1.0);
}

void main() {
    vec2 t = floor(gl_FragCoord.xy) + vec2(uOutAt);
    vec3 sum = vec3(0.0);
    for (int y = 0; y < uSamples; y++) {
        for (int x = 0; x < uSamples; x++) {
            vec2 at = (t + (vec2(float(x), float(y)) + 0.5) / float(uSamples)) * uScale;
            sum += large(ivec2(floor(at)));
        }
    }
    color = vec4(sum / float(uSamples * uSamples), 1.0);
}
"""


def _ints(*values):
    array = jarray(jint)(len(values))
    for index, value in enumerate(values):
        array[index] = value
    return array


def tiles(width, height, tile=None, pad=None):
    """[(core x0, y0, x1, y1), (padded x0, y0, x1, y1)] covering the picture."""
    tile, pad = tile or TILE, PAD if pad is None else pad
    core = tile - 2 * pad
    result = []
    for y in range(0, height, core):
        for x in range(0, width, core):
            x1, y1 = min(width, x + core), min(height, y + core)
            result.append(((x, y, x1, y1), (max(0, x - pad), max(0, y - pad),
                                             min(width, x1 + pad), min(height, y1 + pad))))
    return result


class _Gpu:
    def __init__(self):
        self.display = self.context = self.surface = None
        display = EGL14.eglGetDisplay(jint(0))
        version = _ints(0, 0)
        if not EGL14.eglInitialize(display, version, 0, version, 1):
            raise RuntimeError("EGL не инициализирован")
        self.display = display
        configs = jarray(EGLConfig)(1)
        count = _ints(0)
        attributes = _ints(EGL14.EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
                           EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                           EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8,
                           EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8, EGL14.EGL_NONE)
        if not EGL14.eglChooseConfig(display, attributes, 0, configs, 0, 1, count, 0) or count[0] < 1:
            raise RuntimeError("GPU не поддерживает OpenGL ES 3")
        self.context = EGL14.eglCreateContext(
            display, configs[0], EGL14.EGL_NO_CONTEXT,
            _ints(EGL14.EGL_CONTEXT_CLIENT_VERSION, 3, EGL14.EGL_NONE), 0)
        self.surface = EGL14.eglCreatePbufferSurface(
            display, configs[0], _ints(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
        if not EGL14.eglMakeCurrent(display, self.surface, self.surface, self.context):
            code = EGL14.eglGetError()
            self.close()
            raise RuntimeError("OpenGL ES 3 не запустился: 0x%x" % code)

    def close(self):
        # destroying the context frees every texture, buffer and program with it
        if self.display is None:
            return
        EGL14.eglMakeCurrent(self.display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE,
                             EGL14.EGL_NO_CONTEXT)
        if self.surface is not None:
            EGL14.eglDestroySurface(self.display, self.surface)
        if self.context is not None:
            EGL14.eglDestroyContext(self.display, self.context)
        EGL14.eglReleaseThread()
        self.display = self.context = self.surface = None


def _compile(kind, source):
    shader = GLES30.glCreateShader(kind)
    GLES30.glShaderSource(shader, source)
    GLES30.glCompileShader(shader)
    status = _ints(0)
    GLES30.glGetShaderiv(shader, GLES30.GL_COMPILE_STATUS, status, 0)
    if status[0] == 0:
        raise RuntimeError("шейдер не собрался: %s" % GLES30.glGetShaderInfoLog(shader))
    return shader


def _link(fragment, blocks=0):
    program = GLES30.glCreateProgram()
    GLES30.glAttachShader(program, _compile(GLES30.GL_VERTEX_SHADER, VERTEX))
    GLES30.glAttachShader(program, _compile(GLES30.GL_FRAGMENT_SHADER, fragment))
    GLES30.glLinkProgram(program)
    status = _ints(0)
    GLES30.glGetProgramiv(program, GLES30.GL_LINK_STATUS, status, 0)
    if status[0] == 0:
        raise RuntimeError("программа не слинковалась: %s" % GLES30.glGetProgramInfoLog(program))
    for index in range(blocks):
        GLES30.glUniformBlockBinding(
            program, GLES30.glGetUniformBlockIndex(program, "Block%d" % index), index)
    return program


def _texture(target):
    names = _ints(0)
    GLES30.glGenTextures(1, names, 0)
    GLES30.glBindTexture(target, names[0])
    for key, value in ((GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_NEAREST),
                       (GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_NEAREST),
                       (GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE),
                       (GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)):
        GLES30.glTexParameteri(target, key, value)
    return names[0]


def _read_weights(path):
    size = os.path.getsize(path)
    if size != STRIDE * ((LAYERS - 1) * FEATURE_GROUPS + OUTPUT_GROUPS):
        raise RuntimeError("файл весов нейросети повреждён")
    data = ByteBuffer.allocateDirect(size).order(ByteOrder.nativeOrder())
    stream = FileInputStream(path)
    try:
        channel = stream.getChannel()
        while data.hasRemaining():
            if channel.read(data) < 0:
                raise RuntimeError("файл весов нейросети обрезан")
    finally:
        stream.close()
    data.position(0)
    return data, size


class _Network:
    """GL objects of one run. Needs a current ES 3 context."""

    def __init__(self, weights_path):
        self.programs = self._programs()
        self.assemble = _link(ASSEMBLE)

        data, size = _read_weights(weights_path)
        buffer = _ints(0)
        GLES30.glGenBuffers(1, buffer, 0)
        self.weights = buffer[0]
        GLES30.glBindBuffer(GLES30.GL_UNIFORM_BUFFER, self.weights)
        GLES30.glBufferData(GLES30.GL_UNIFORM_BUFFER, size, data, GLES30.GL_STATIC_DRAW)

        GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
        self.features = []
        for _ in range(2):
            self.features.append(_texture(GLES30.GL_TEXTURE_2D_ARRAY))
            GLES30.glTexImage3D(GLES30.GL_TEXTURE_2D_ARRAY, 0, GLES30.GL_RGBA16F, TILE, TILE,
                                FEATURE_GROUPS, 0, GLES30.GL_RGBA, GLES30.GL_HALF_FLOAT, None)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        self.input = _texture(GLES30.GL_TEXTURE_2D)
        self.target = _texture(GLES30.GL_TEXTURE_2D)
        framebuffers = _ints(0, 0)
        GLES30.glGenFramebuffers(2, framebuffers, 0)
        self.layer_buffer, self.image_buffer = framebuffers[0], framebuffers[1]

        vertices = ByteBuffer.allocateDirect(32).order(ByteOrder.nativeOrder()).asFloatBuffer()
        for value in (-1, -1, 1, -1, -1, 1, 1, 1):
            vertices.put(jfloat(value))
        vertices.position(0)
        self.vertices = vertices        # must stay alive while drawing
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, False, 0, vertices)
        self._check("подготовка")

    def _programs(self):
        failure = None
        for count in OUTPUTS_PER_DRAW:
            try:
                self.per_draw = count
                programs = {}
                for first in (True, False):
                    program = _link(convolution_shader(first, count), count)
                    GLES30.glUseProgram(program)
                    name = "uInput" if first else "uFeatures"
                    GLES30.glUniform1i(GLES30.glGetUniformLocation(program, name),
                                       0 if first else 1)
                    programs[first] = (program, GLES30.glGetUniformLocation(program, "uSize"))
                return programs
            except RuntimeError as error:
                failure = error
        raise failure

    def _check(self, stage):
        error = GLES30.glGetError()
        if error != GLES30.GL_NO_ERROR:
            raise RuntimeError("ошибка OpenGL 0x%x (%s)" % (error, stage))

    def _draw(self):
        GLES30.glDrawArrays(GLES30.GL_TRIANGLE_STRIP, 0, 4)

    def forward(self, width, height):
        """Runs all layers on the piece already uploaded; returns the result texture."""
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, self.layer_buffer)
        GLES30.glViewport(0, 0, width, height)
        count = self.per_draw
        attachments = _ints(*[GLES30.GL_COLOR_ATTACHMENT0 + i for i in range(count)])
        GLES30.glDrawBuffers(count, attachments, 0)
        source = None
        for layer in range(LAYERS):
            first = layer == 0
            destination = self.features[layer % 2]
            program, size_location = self.programs[first]
            GLES30.glUseProgram(program)
            GLES30.glUniform2i(size_location, width, height)
            if not first:
                GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D_ARRAY, source)
            block_size = (9 if first else 9 * FEATURE_GROUPS) * 64 + 32
            groups = OUTPUT_GROUPS if layer == LAYERS - 1 else FEATURE_GROUPS
            for group in range(0, groups, count):
                for i in range(count):
                    GLES30.glFramebufferTextureLayer(
                        GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0 + i,
                        destination, 0, group + i)
                    GLES30.glBindBufferRange(
                        GLES30.GL_UNIFORM_BUFFER, i, self.weights,
                        (layer * FEATURE_GROUPS + group + i) * STRIDE, block_size)
                if first and group == 0:
                    if (GLES30.glCheckFramebufferStatus(GLES30.GL_FRAMEBUFFER)
                            != GLES30.GL_FRAMEBUFFER_COMPLETE):
                        raise RuntimeError("GPU не умеет рисовать в float-текстуры")
                self._draw()
            source = destination
            if layer % 4 == 3:
                GLES30.glFinish()       # lets the screen get its turn on the GPU
        self._check("слои")
        return source

    def piece(self, bitmap, box, core, in_size, out_size):
        """One tile: returns (output x, y, bitmap)."""
        (x0, y0, x1, y1), (px0, py0, px1, py1) = core, box
        width, height = px1 - px0, py1 - py0
        (in_w, in_h), (out_w, out_h) = in_size, out_size
        part = Bitmap.createBitmap(bitmap, px0, py0, width, height)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, self.input)
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, part, 0)
        if not part.equals(bitmap):
            part.recycle()

        result = self.forward(width, height)

        # the part of the output this tile is responsible for
        left, right = int(round(x0 * out_w / in_w)), int(round(x1 * out_w / in_w))
        top, bottom = int(round(y0 * out_h / in_h)), int(round(y1 * out_h / in_h))
        w, h = right - left, bottom - top

        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, self.target)
        GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA, w, h, 0,
                            GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, None)
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, self.image_buffer)
        GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0,
                                      GLES30.GL_TEXTURE_2D, self.target, 0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, self.input)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D_ARRAY, result)

        program = self.assemble
        GLES30.glUseProgram(program)

        def location(name):
            return GLES30.glGetUniformLocation(program, name)

        GLES30.glUniform1i(location("uInput"), 0)
        GLES30.glUniform1i(location("uFeatures"), 1)
        GLES30.glUniform2i(location("uSize"), width, height)
        GLES30.glUniform2i(location("uTileAt"), px0, py0)
        GLES30.glUniform2i(location("uOutAt"), left, top)
        scale_x, scale_y = 4.0 * in_w / out_w, 4.0 * in_h / out_h
        GLES30.glUniform2f(location("uScale"), jfloat(scale_x), jfloat(scale_y))
        samples = max(1, min(4, int(math.ceil(max(scale_x, scale_y) - 0.01))))
        GLES30.glUniform1i(location("uSamples"), samples)
        GLES30.glViewport(0, 0, w, h)
        self._draw()

        pixels = ByteBuffer.allocateDirect(w * h * 4).order(ByteOrder.nativeOrder())
        GLES30.glReadPixels(0, 0, w, h, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, pixels)
        self._check("сборка")
        pixels.position(0)
        output = Bitmap.createBitmap(w, h, BitmapConfig.ARGB_8888)
        output.copyPixelsFromBuffer(pixels)
        return left, top, output


def upscale(bitmap, out_width, out_height, progress=None, weights_path=None):
    """bitmap -> new bitmap of out_width x out_height (at most 4x the input).

    progress(done, total) is called between tiles; returning False cancels.
    """
    width, height = bitmap.getWidth(), bitmap.getHeight()
    plan = tiles(width, height)
    gpu = _Gpu()
    output = None
    try:
        network = _Network(weights_path or WEIGHTS)
        output = Bitmap.createBitmap(out_width, out_height, BitmapConfig.ARGB_8888)
        canvas = Canvas(output)
        for number, (core, box) in enumerate(plan):
            if progress is not None and progress(number, len(plan)) is False:
                raise Cancelled()
            left, top, part = network.piece(bitmap, box, core, (width, height),
                                            (out_width, out_height))
            canvas.drawBitmap(part, jfloat(left), jfloat(top), None)
            part.recycle()
        result, output = output, None
        return result
    finally:
        gpu.close()
        if output is not None:
            output.recycle()
