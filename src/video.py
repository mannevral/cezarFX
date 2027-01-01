"""Effects on video.

Telegram draws every frame of an edited video, both in the editor and while
re-encoding it for sending, through FilterShaders (the "adjust" tool). We run
the same engine as for photos on its output texture, right after its last pass,
so the screen and the sent file match. Cropping and drawings are applied by the
app afterwards, as usual.

Which effect a video has is stored inside its SavedFilterState, in blurAngle:
a value that means nothing while blur is off (video has no blur) and that the
app copies, saves and restores together with the rest of the edit.
"""

import math
import traceback
import zlib

from java import cast, dynamic_proxy, jarray, jclass, jfloat, jint

from android_utils import run_on_ui_thread
from hook_utils import get_private_field

import effects
import filters
import shaders

GLES20 = jclass("android.opengl.GLES20")
ByteBuffer = jclass("java.nio.ByteBuffer")
ByteOrder = jclass("java.nio.ByteOrder")
System = jclass("java.lang.System")
PointF = jclass("android.graphics.PointF")
FilterShaders = jclass("org.telegram.ui.Components.FilterShaders")
ShadersDelegate = jclass("org.telegram.ui.Components.FilterShaders$FilterShadersDelegate")
ViewDelegate = jclass("org.telegram.ui.Components.VideoEditTextureView$VideoEditTextureViewDelegate")
SavedFilterState = jclass("org.telegram.messenger.MediaController$SavedFilterState")

CODE_BASE = 5000000         # far outside any real blur angle; exact as a float
MAX_RENDERERS = 4

_VALUES = ("enhanceValue", "softenSkinValue", "exposureValue", "contrastValue", "warmthValue",
           "saturationValue", "fadeValue", "tintShadowsColor", "tintHighlightsColor",
           "highlightsValue", "shadowsValue", "vignetteValue", "grainValue", "blurType",
           "sharpenValue")
_OTHER = ("curvesToolValue", "blurExcludeSize", "blurExcludePoint", "blurExcludeBlurSize",
          "blurAngle")


import audio_fx
import media_chain

EFFECT_BY_CODE = media_chain.EFFECT_BY_CODE
CODE_BY_EFFECT = media_chain.CODE_BY_EFFECT
VIDEO_EFFECT_IDS = media_chain.VIDEO_EFFECT_IDS
MAX_CHAIN_STEPS = media_chain.MAX_VIDEO_CHAIN_STEPS


def encode_video_chain(chain):
    return media_chain.encode_video_chain(chain)


def decode_video_chain(value):
    return media_chain.decode_video_chain(value)


def encode_audio_chain(chain):
    return media_chain.encode_audio_chain(chain)


def decode_audio_chain(value, point=None):
    return media_chain.decode_audio_chain(value, point)


def chain_of(state):
    if state is None:
        return ()
    if int(state.blurType) == 0:
        return media_chain.decode_video_chain_parts(state.blurAngle, state.blurExcludeBlurSize)
    return decode_video_chain(state.blurAngle)


def effect_of(state):
    chain = chain_of(state)
    return chain[-1][0] if chain else None


def audio_chain_of(state):
    if state is None or int(state.blurType) != 0:
        return ()
    return decode_audio_chain(state.blurExcludeSize, state.blurExcludePoint)


def _copy_state(state):
    copy = SavedFilterState()
    if state is not None:
        for name in _VALUES + _OTHER:
            setattr(copy, name, getattr(state, name))
        copy.blurExcludePoint = PointF(state.blurExcludePoint.x, state.blurExcludePoint.y)
    else:
        copy.blurExcludeSize = 0.35
        copy.blurExcludePoint = PointF(0.5, 0.5)
        copy.blurExcludeBlurSize = 0.15
    return copy


def with_chain(state, chain):
    copy = _copy_state(state)
    if chain:
        normalized = tuple(chain)
        if len(normalized) > MAX_CHAIN_STEPS:
            raise ValueError("видео поддерживает максимум четыре эффекта в цепочке")
        if len(normalized) > 2 and int(copy.blurType) != 0:
            raise ValueError("при включённом штатном размытии можно объединить максимум два эффекта")
        first, second = media_chain.encode_video_chain_parts(normalized)
        copy.blurAngle = float(first)
        if second is not None:
            copy.blurExcludeBlurSize = float(second)
        elif int(copy.blurType) == 0:
            copy.blurExcludeBlurSize = 0.15
        return copy
    if chain_of(copy):
        copy.blurAngle = math.pi / 2
        if int(copy.blurType) == 0:
            copy.blurExcludeBlurSize = 0.15
    untouched = all(not getattr(copy, name) for name in _VALUES)
    if untouched and copy.curvesToolValue.shouldBeSkipped() and not audio_chain_of(copy):
        return None
    return copy


def with_effect(state, effect_id):
    return with_chain(state, ((effect_id, 1),) if effect_id is not None else ())


def with_audio_chain(state, chain):
    copy = _copy_state(state)
    if int(copy.blurType) != 0:
        if chain:
            raise ValueError("сначала отключите штатное размытие: его настройки заняты")
        return copy
    encoded, point_x, point_y = encode_audio_chain(chain)
    copy.blurExcludeSize = encoded
    copy.blurExcludePoint.set(point_x, point_y)
    untouched = all(not getattr(copy, name) for name in _VALUES)
    if untouched and copy.curvesToolValue.shouldBeSkipped() and not chain_of(copy) and not chain:
        return None
    return copy


class _ThreadReady(dynamic_proxy(ViewDelegate)):
    def __init__(self, state):
        super().__init__()
        self.state = state

    def onEGLThreadAvailable(self, thread):
        thread.setFilterGLThreadDelegate(FilterShaders.getFilterShadersDelegate(self.state))


def show_in_editor(view, state):
    """view: the editor's VideoEditTextureView."""
    view.setDelegate(None if state is None else _ThreadReady(state))
    thread = get_private_field(view, "eglThread")
    if thread is not None:
        thread.requestRender(False, True, False)    # redraw even when paused


# ---- drawing ----

def _ints(*values):
    array = jarray(jint)(len(values))
    for index, value in enumerate(values):
        array[index] = value
    return array


def _get(name):
    value = _ints(0, 0, 0, 0)
    GLES20.glGetIntegerv(name, value, 0)
    return value


class _Texture:
    def __init__(self, name, width, height, owned=True):
        self.name, self.width, self.height, self.owned = name, width, height, owned


class GlBackend:
    """The engine's backend on GL textures, living in the caller's context."""

    def __init__(self):
        self.programs = {}
        self.locations = {}
        self.free = {}          # (w, h) -> textures ready for reuse
        self.all = []
        self.effect = None
        self.frame = 0
        names = _ints(0)
        GLES20.glGenFramebuffers(1, names, 0)
        self.framebuffer = names[0]
        quad = ByteBuffer.allocateDirect(32).order(ByteOrder.nativeOrder()).asFloatBuffer()
        for value in (-1, -1, 1, -1, -1, 1, 1, 1):
            quad.put(jfloat(value))
        quad.position(0)
        self.quad = quad

    # ---- backend interface ----

    def size(self, image):
        return image.width, image.height

    def resize(self, image, width, height, smooth):
        return self._draw(shaders.COPY, [image], {}, width, height, smooth)

    def jpeg(self, image, quality):
        # no real JPEG per frame: the shader imitates its blocks and banding
        return self._draw(shaders.JPEG_LIKE, [image],
                          {"uTexel": (1.0 / image.width, 1.0 / image.height),
                           "uQuality": (quality / 100.0, 0.0)}, image.width, image.height)

    def shade(self, fragment, images, uniforms, width, height):
        return self._draw(fragment, images, uniforms, width, height)

    def release(self, image):
        if image is not None and image.owned:
            self.free.setdefault((image.width, image.height), []).append(image)

    # ---- one frame ----

    def apply(self, chain, texture, width, height):
        """Render an ordered effect chain into the app-owned video texture."""
        viewport = _get(GLES20.GL_VIEWPORT)
        framebuffer = _get(GLES20.GL_FRAMEBUFFER_BINDING)[0]
        program = _get(GLES20.GL_CURRENT_PROGRAM)[0]
        unit = _get(GLES20.GL_ACTIVE_TEXTURE)[0]
        bound = []              # we use the first three texture units
        for index in range(3):
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + index)
            bound.append(_get(GLES20.GL_TEXTURE_BINDING_2D)[0])
        blend = GLES20.glIsEnabled(GLES20.GL_BLEND)
        try:
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0)
            if tuple(chain) != self.effect:
                self._trim()
                self.effect = tuple(chain)
            self.frame += 1
            source = _Texture(texture, width, height, owned=False)
            output = effects.run_chain(chain, self, source)
            try:
                self._pass(shaders.COPY, [output], {}, source)
            finally:
                self.release(output)
        finally:
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, framebuffer)
            GLES20.glViewport(viewport[0], viewport[1], viewport[2], viewport[3])
            GLES20.glUseProgram(program)
            for index, name in enumerate(bound):
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + index)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, name)
            GLES20.glActiveTexture(unit)
            if blend:
                GLES20.glEnable(GLES20.GL_BLEND)

    def _trim(self):
        for textures in self.free.values():
            for item in textures:
                GLES20.glDeleteTextures(1, _ints(item.name), 0)
                self.all.remove(item)
        self.free = {}

    # ---- GL ----

    def _texture(self, width, height):
        ready = self.free.get((width, height))
        if ready:
            return ready.pop()
        names = _ints(0)
        GLES20.glGenTextures(1, names, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, names[0])
        for key, value in ((GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR),
                           (GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR),
                           (GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE),
                           (GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)):
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, key, value)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGBA, width, height, 0,
                            GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, None)
        texture = _Texture(names[0], width, height)
        self.all.append(texture)
        return texture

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

    def _location(self, program, name):
        key = (program, name)
        if key not in self.locations:
            self.locations[key] = GLES20.glGetUniformLocation(program, name)
        return self.locations[key]

    def _draw(self, fragment, images, uniforms, width, height, smooth=True):
        target = self._texture(width, height)
        self._pass(fragment, images, uniforms, target, smooth)
        return target

    def _pass(self, fragment, images, uniforms, target, smooth=True):
        program = self._program(fragment)
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, self.framebuffer)
        GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0,
                                      GLES20.GL_TEXTURE_2D, target.name, 0)
        GLES20.glViewport(0, 0, target.width, target.height)
        GLES20.glUseProgram(program)
        for index, (name, image) in enumerate(zip(("uImage", "uGlow", "uHigh"), images)):
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + index)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, image.name)
            GLES20.glUniform1i(self._location(program, name), index)
        if not smooth:
            self._filter(images[0], GLES20.GL_NEAREST)
        values = dict(uniforms)
        # grain moves from frame to frame (a location of -1 is simply ignored)
        values["uSeed"] = (float(self.frame * 37 % 211), float(self.frame * 91 % 197))
        for name, value in values.items():
            setter = getattr(GLES20, "glUniform%df" % len(value))
            setter(self._location(program, name), *[jfloat(v) for v in value])
        GLES20.glEnableVertexAttribArray(0)
        GLES20.glVertexAttribPointer(0, 2, GLES20.GL_FLOAT, False, 0, self.quad)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
        if not smooth:
            self._filter(images[0], GLES20.GL_LINEAR)

    def _filter(self, image, mode):
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, image.name)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, mode)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, mode)


class FrameHook:
    """Callback for FilterShaders.drawBlurPass, on the app's GL threads."""

    def __init__(self, log, report):
        self.log = log
        self.report = report            # (text), UI thread, once per effect
        self.renderers = {}             # FilterShaders identity -> GlBackend
        self.failed = set()
        self.active = True

    def after_blur_pass(self, param):
        if not self.active:
            return
        chain = ()
        try:
            filter_shaders = param.thisObject
            delegate = get_private_field(filter_shaders, "delegate")
            if delegate is None:
                return
            chain = decode_video_chain(cast(ShadersDelegate, delegate).getBlurAngle())
            if not chain or not get_private_field(filter_shaders, "isVideo"):
                return
            texture = filter_shaders.getRenderTexture(0 if param.getResult() else 1)
            self._renderer(filter_shaders).apply(
                chain, texture, filter_shaders.getRenderBufferWidth(),
                filter_shaders.getRenderBufferHeight())
        except BaseException as error:      # the app's frame must never fail because of us
            if chain not in self.failed:
                self.failed.add(chain)
                self.log(traceback.format_exc())
                text = str(error)
                run_on_ui_thread(lambda: self.report(text))

    def _renderer(self, filter_shaders):
        key = System.identityHashCode(filter_shaders)
        renderer = self.renderers.get(key)
        if renderer is None or not GLES20.glIsFramebuffer(renderer.framebuffer):
            # old entries belong to destroyed contexts: their objects are gone with them
            while len(self.renderers) >= MAX_RENDERERS:
                self.renderers.pop(next(iter(self.renderers)))
            renderer = self.renderers[key] = GlBackend()
        return renderer
