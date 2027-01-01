"""Android implementation: Bitmap APIs plus an offscreen OpenGL ES 2.0 context.

One instance serves one job on one worker thread and must be closed there.
"""

from java import jarray, jclass, jfloat, jint

import neural
import shaders

Bitmap = jclass("android.graphics.Bitmap")
BitmapConfig = jclass("android.graphics.Bitmap$Config")
CompressFormat = jclass("android.graphics.Bitmap$CompressFormat")
BitmapFactory = jclass("android.graphics.BitmapFactory")
BitmapOptions = jclass("android.graphics.BitmapFactory$Options")
Canvas = jclass("android.graphics.Canvas")
Color = jclass("android.graphics.Color")
Matrix = jclass("android.graphics.Matrix")
Paint = jclass("android.graphics.Paint")
RectF = jclass("android.graphics.RectF")
EGL14 = jclass("android.opengl.EGL14")
EGLConfig = jclass("android.opengl.EGLConfig")
GLES20 = jclass("android.opengl.GLES20")
GLUtils = jclass("android.opengl.GLUtils")
ByteArrayOutputStream = jclass("java.io.ByteArrayOutputStream")
FileOutputStream = jclass("java.io.FileOutputStream")
ByteBuffer = jclass("java.nio.ByteBuffer")
ByteOrder = jclass("java.nio.ByteOrder")


def load_upright(path, angle, invert, max_side):
    """Decode path as an opaque, EXIF-rotated ARGB_8888 bitmap of at most max_side."""
    bounds = BitmapOptions()
    bounds.inJustDecodeBounds = True
    BitmapFactory.decodeFile(path, bounds)
    width, height = bounds.outWidth, bounds.outHeight
    if width <= 0 or height <= 0:
        raise RuntimeError("формат изображения не читается")
    options = BitmapOptions()
    sample = 1
    while max(width, height) / (sample * 2) >= max_side:
        sample *= 2
    options.inSampleSize = sample
    options.inPreferredConfig = BitmapConfig.ARGB_8888
    try:
        # wide gamut photos (Display P3 etc.) are converted to sRGB while decoding
        ColorSpace = jclass("android.graphics.ColorSpace")
        options.inPreferredColorSpace = ColorSpace.get(jclass("android.graphics.ColorSpace$Named").SRGB)
    except Exception:
        pass  # before Android 8 there are no colour spaces
    decoded = BitmapFactory.decodeFile(path, options)
    if decoded is None:
        raise RuntimeError("не удалось декодировать изображение")

    scale = min(1.0, float(max_side) / max(decoded.getWidth(), decoded.getHeight()))
    matrix = Matrix()
    matrix.postScale(jfloat(scale), jfloat(scale))
    # same order of operations as MediaController.PhotoEntry.rebuildPhoto
    if angle:
        matrix.postRotate(jfloat(angle))
        if invert == 1:
            matrix.postScale(jfloat(-1), jfloat(1))
        elif invert == 2:
            matrix.postScale(jfloat(1), jfloat(-1))
    area = RectF(jfloat(0), jfloat(0), jfloat(decoded.getWidth()), jfloat(decoded.getHeight()))
    matrix.mapRect(area)
    matrix.postTranslate(jfloat(-area.left), jfloat(-area.top))

    result = Bitmap.createBitmap(max(1, int(round(area.width()))), max(1, int(round(area.height()))),
                                 BitmapConfig.ARGB_8888)
    canvas = Canvas(result)
    canvas.drawColor(jint(Color.WHITE))  # transparent PNG pixels become white, not black
    canvas.drawBitmap(decoded, matrix, Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG))
    decoded.recycle()
    return result


def save_jpeg(bitmap, path, quality):
    stream = FileOutputStream(path)
    try:
        if not bitmap.compress(CompressFormat.JPEG, quality, stream):
            raise RuntimeError("не удалось сохранить JPEG")
    finally:
        stream.close()


def _ints(*values):
    array = jarray(jint)(len(values))
    for index, value in enumerate(values):
        array[index] = value
    return array


class AndroidBackend:

    def __init__(self, progress=None):
        self.progress = progress    # progress(done, total) -> False to cancel
        self.display = None
        self.context = None
        self.surface = None
        self.programs = {}
        self.quad = None

    # ---- bitmap operations ----

    def size(self, image):
        return image.getWidth(), image.getHeight()

    def resize(self, image, width, height, smooth):
        result = Bitmap.createScaledBitmap(image, width, height, smooth)
        if image.getWidth() == width and image.getHeight() == height:
            result = image.copy(BitmapConfig.ARGB_8888, False)
        return result

    def jpeg(self, image, quality):
        stream = ByteArrayOutputStream()
        image.compress(CompressFormat.JPEG, quality, stream)
        data = stream.toByteArray()
        options = BitmapOptions()
        options.inPreferredConfig = BitmapConfig.ARGB_8888
        return BitmapFactory.decodeByteArray(data, 0, len(data), options)

    def neural(self, image, width, height):
        # has a context of its own (ES 3), released before this backend makes one
        return neural.upscale(image, width, height, self.progress)

    def mix(self, bottom, top, share):
        result = bottom.copy(BitmapConfig.ARGB_8888, True)
        paint = Paint()
        paint.setAlpha(int(round(share * 255)))
        Canvas(result).drawBitmap(top, jfloat(0), jfloat(0), paint)
        return result

    def release(self, image):
        if image is not None and not image.isRecycled():
            image.recycle()

    # ---- OpenGL ----

    def _init_gl(self):
        if self.context is not None:
            return
        display = EGL14.eglGetDisplay(jint(0))
        version = _ints(0, 0)
        if not EGL14.eglInitialize(display, version, 0, version, 1):
            raise RuntimeError("EGL не инициализирован")
        self.display = display
        configs = jarray(EGLConfig)(1)
        count = _ints(0)
        attributes = _ints(EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                           EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                           EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8,
                           EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
                           EGL14.EGL_NONE)
        if not EGL14.eglChooseConfig(display, attributes, 0, configs, 0, 1, count, 0) or count[0] < 1:
            raise RuntimeError("нет подходящей EGL-конфигурации")
        context = EGL14.eglCreateContext(display, configs[0], EGL14.EGL_NO_CONTEXT,
                                         _ints(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE), 0)
        surface = EGL14.eglCreatePbufferSurface(
            display, configs[0], _ints(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
        self.context = context
        self.surface = surface
        if not EGL14.eglMakeCurrent(display, surface, surface, context):
            raise RuntimeError("eglMakeCurrent: 0x%x" % EGL14.eglGetError())

        vertices = ByteBuffer.allocateDirect(32).order(ByteOrder.nativeOrder()).asFloatBuffer()
        for value in (-1, -1, 1, -1, -1, 1, 1, 1):
            vertices.put(jfloat(value))
        vertices.position(0)
        self.quad = vertices

    def _compile(self, kind, source):
        shader = GLES20.glCreateShader(kind)
        GLES20.glShaderSource(shader, source)
        GLES20.glCompileShader(shader)
        status = _ints(0)
        GLES20.glGetShaderiv(shader, GLES20.GL_COMPILE_STATUS, status, 0)
        if status[0] == 0:
            raise RuntimeError("шейдер не собрался: %s" % GLES20.glGetShaderInfoLog(shader))
        return shader

    def _program(self, fragment):
        program = self.programs.get(fragment)
        if program is None:
            program = GLES20.glCreateProgram()
            GLES20.glAttachShader(program, self._compile(GLES20.GL_VERTEX_SHADER, shaders.VERTEX))
            GLES20.glAttachShader(program, self._compile(GLES20.GL_FRAGMENT_SHADER, fragment))
            GLES20.glBindAttribLocation(program, 0, "aPos")
            GLES20.glLinkProgram(program)
            status = _ints(0)
            GLES20.glGetProgramiv(program, GLES20.GL_LINK_STATUS, status, 0)
            if status[0] == 0:
                raise RuntimeError("программа не слинковалась: %s" % GLES20.glGetProgramInfoLog(program))
            self.programs[fragment] = program
        return program

    def _texture(self):
        names = _ints(0)
        GLES20.glGenTextures(1, names, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, names[0])
        for key, value in ((GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR),
                           (GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR),
                           (GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE),
                           (GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)):
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, key, value)
        return names[0]

    def shade(self, fragment, images, uniforms, width, height):
        self._init_gl()
        program = self._program(fragment)
        textures = []
        framebuffer = _ints(0)
        try:
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            target = self._texture()
            textures.append(target)
            GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGBA, width, height, 0,
                                GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, None)
            GLES20.glGenFramebuffers(1, framebuffer, 0)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, framebuffer[0])
            GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0,
                                          GLES20.GL_TEXTURE_2D, target, 0)
            if GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) != GLES20.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError("GPU не принял буфер %dx%d" % (width, height))

            GLES20.glUseProgram(program)
            for unit, (name, image) in enumerate(zip(("uImage", "uGlow", "uHigh"), images)):
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                textures.append(self._texture())
                GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, image, 0)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(program, name), unit)
            for name, values in uniforms.items():
                setter = getattr(GLES20, "glUniform%df" % len(values))
                setter(GLES20.glGetUniformLocation(program, name), *[jfloat(v) for v in values])

            GLES20.glViewport(0, 0, width, height)
            GLES20.glEnableVertexAttribArray(0)
            GLES20.glVertexAttribPointer(0, 2, GLES20.GL_FLOAT, False, 0, self.quad)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)

            pixels = ByteBuffer.allocateDirect(width * height * 4).order(ByteOrder.nativeOrder())
            GLES20.glReadPixels(0, 0, width, height, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, pixels)
            error = GLES20.glGetError()
            if error != GLES20.GL_NO_ERROR:
                raise RuntimeError("ошибка OpenGL 0x%x" % error)
            pixels.position(0)
            result = Bitmap.createBitmap(width, height, BitmapConfig.ARGB_8888)
            result.copyPixelsFromBuffer(pixels)
            return result
        finally:
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, 0)
            if framebuffer[0]:
                GLES20.glDeleteFramebuffers(1, framebuffer, 0)
            for name in textures:
                GLES20.glDeleteTextures(1, _ints(name), 0)

    def close(self):
        if self.display is None:
            return
        if self.context is not None:
            for program in self.programs.values():
                GLES20.glDeleteProgram(program)
            EGL14.eglMakeCurrent(self.display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE,
                                 EGL14.EGL_NO_CONTEXT)
            EGL14.eglDestroySurface(self.display, self.surface)
            EGL14.eglDestroyContext(self.display, self.context)
        EGL14.eglReleaseThread()
        # no eglTerminate: the display is shared with the app's own renderers
        self.programs = {}
        self.display = self.context = self.surface = self.quad = None
