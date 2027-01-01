"""FilterEngine. Platform independent: all pixel work goes through a backend.

A backend provides: size(img), resize(img, w, h, smooth), jpeg(img, quality),
shade(fragment_source, images, uniforms, w, h), neural(img, w, h),
mix(bottom, top, share) and release(img).
Every call returns a new image; run() never releases the image it was given.
Uniform values are tuples of 2, 3 or 4 floats; images bind to uImage, uGlow, uHigh.
"""

import filters
import shaders

Y2K_OUTPUT_SIDE = 1280
# the largest photo Telegram sends (HD); above that an upscale would be thrown away
UPSCALE_SIDE = 2560
UPSCALE_MAX_FACTOR = 4.0
# bigger pictures are shrunk to this before the network: it works at 4x, and the
# time grows with the area
NEURAL_INPUT_SIDE = 1280
# grain, sharpening and channel offsets are measured on a picture of this size,
# so that a preview looks like the full-resolution result
REFERENCE_SIDE = 1400.0


def fit(width, height, long_side):
    scale = min(1.0, float(long_side) / max(width, height))
    return max(2, int(round(width * scale))), max(2, int(round(height * scale)))


class _Chain:
    """Keeps exactly one intermediate image alive."""

    def __init__(self, backend, source):
        self.backend = backend
        self.source = source
        self.image = source

    def to(self, image):
        if self.image is not self.source:
            self.backend.release(self.image)
        self.image = image
        return self

    def downscale(self, width, height):
        # halving steps: one big bilinear step would skip most source pixels
        while True:
            w, h = self.backend.size(self.image)
            if w <= width * 2 and h <= height * 2:
                break
            self.to(self.backend.resize(self.image, max(width, w // 2), max(height, h // 2), True))
        return self.to(self.backend.resize(self.image, width, height, True))

    def release(self):
        self.to(self.source)


def _texel(w, h):
    return (1.0 / w, 1.0 / h)


# ---- the two original effects (unchanged pipelines) ----

def y2k(backend, source, p):
    width, height = backend.size(source)
    out_w, out_h = fit(width, height, Y2K_OUTPUT_SIDE)
    w, h = fit(width, height, p["sensor"])
    first, second, last = p["jpeg"]
    chain = _Chain(backend, source).downscale(w, h)
    chain.to(backend.shade(shaders.Y2K_CAMERA, [chain.image],
                           {"uTexel": _texel(w, h), "uGrade": (p["grade"], p["noise"])}, w, h))
    chain.to(backend.jpeg(chain.image, first))
    if p["rescale"]:
        # saved again by a "forum": slightly rescaled and recompressed
        k = p["rescale"]
        chain.to(backend.resize(chain.image, max(2, int(w * k)), max(2, int(h * k)), True))
        chain.to(backend.resize(chain.image, w, h, True))
    chain.to(backend.jpeg(chain.image, second))
    chain.to(backend.shade(shaders.Y2K_SHARPEN, [chain.image],
                           {"uTexel": _texel(w, h), "uSharp": (p["sharp"], 0.0)}, w, h))
    chain.to(backend.jpeg(chain.image, last))
    if p["pixels"]:
        # nearest 2x gives visible pixels, the smooth step afterwards softens them
        chain.to(backend.resize(chain.image, w * 2, h * 2, False))
    chain.to(backend.resize(chain.image, out_w, out_h, True))
    return chain.image


def vibe(backend, source, p):
    width, height = backend.size(source)
    tiny_w, tiny_h = fit(width, height, 40)
    mid_w, mid_h = fit(width, height, 320)
    glow = _Chain(backend, source).downscale(tiny_w, tiny_h)
    glow.to(backend.resize(glow.image, tiny_w * 3, tiny_h * 3, True))
    glow.to(backend.resize(glow.image, mid_w, mid_h, True))
    try:
        return backend.shade(shaders.VIBE, [source, glow.image],
                             {"uTexel": _texel(width, height), "uStrength": (p["strength"], 0.0)},
                             width, height)
    finally:
        glow.release()


# ---- profile driven grading ----

def _blur(backend, chain, radius):
    """Two-pass gaussian on the chain image; radius is a fraction of its long side."""
    w, h = backend.size(chain.image)
    step = radius * max(w, h) / 4.0
    chain.to(backend.shade(shaders.BLUR, [chain.image], {"uStep": (step / w, 0.0)}, w, h))
    chain.to(backend.shade(shaders.BLUR, [chain.image], {"uStep": (0.0, step / h)}, w, h))


def _uniforms(p, width, height):
    scale = max(width, height) / REFERENCE_SIDE
    mono = tuple(p["mono_weights"]) + (p["mono"],)
    return {
        "uTexel": _texel(width, height),
        "uRef": (scale / width, scale / height),
        "uTone": (p["exposure"], p["contrast"], p["shadows"], p["highlights"]),
        "uLevels": (p["black"], p["white"], p["gamma"], p["clarity"]),
        "uColor": (p["saturation"], p["temperature"], p["tint"], p["skin"]),
        "uHue": p["hue"],
        "uMixR": p["mix_r"], "uMixG": p["mix_g"], "uMixB": p["mix_b"],
        "uMono": mono,
        "uShadowTint": p["shadow_tint"], "uMidTint": p["mid_tint"], "uHighTint": p["high_tint"],
        "uGrain": (p["grain"], p["grain_size"], p["grain_chroma"]),
        "uOptics": (p["vignette"], p["bloom"], p["halation"], p["haze"]),
        "uBloomColor": p["bloom_color"], "uHaloColor": p["halo_color"],
        "uFx": (p["sharpen"], p["split"], p["flash"], p["leak"]),
        "uFx2": (p["glitch"], p["foliage"]),
    }


def grade(backend, source, p):
    width, height = backend.size(source)
    base = _Chain(backend, source)
    glow = high = None
    try:
        if p["sensor"] and p["sensor"] < max(width, height):
            base.downscale(*fit(width, height, p["sensor"]))
            if p["jpeg"]:
                base.to(backend.jpeg(base.image, p["jpeg"]))
            base.to(backend.resize(base.image, width, height, True))
        elif p["jpeg"]:
            base.to(backend.jpeg(base.image, p["jpeg"]))

        glow = _Chain(backend, source).downscale(*fit(width, height, 360))
        _blur(backend, glow, 0.012)
        if p["bloom"] or p["halation"]:
            high = _Chain(backend, source).downscale(*fit(width, height, 480))
            w, h = backend.size(high.image)
            high.to(backend.shade(shaders.HIGHLIGHTS, [high.image],
                                  {"uCut": (p["threshold"], 0.0)}, w, h))
            _blur(backend, high, p["radius"] * 0.5)
            _blur(backend, high, p["radius"])

        return backend.shade(shaders.GRADE, [base.image, glow.image, (high or glow).image],
                             _uniforms(p, width, height), width, height)
    finally:
        for chain in (base, glow, high):
            if chain is not None:
                chain.release()


# ---- Portrait Lite ----

def portrait(backend, source, strength):
    """Approximate center-subject portrait blur for devices without ML segmentation."""
    width, height = backend.size(source)
    amount = max(0.0, min(1.0, float(strength)))
    if amount <= 0.001:
        return backend.resize(source, width, height, True)
    blurred = _Chain(backend, source)
    try:
        # Blur a half-resolution copy to keep memory and GPU time bounded.
        small_w, small_h = max(2, width // 2), max(2, height // 2)
        blurred.downscale(small_w, small_h)
        radius = 0.035 + 0.085 * amount
        _blur(backend, blurred, radius)
        _blur(backend, blurred, radius * 0.72)
        blurred.to(backend.resize(blurred.image, width, height, True))
        return backend.shade(
            shaders.PORTRAIT, [source, blurred.image],
            {"uFocus": (0.50, 0.43, 0.235, 0.345),
             "uFeather": (0.22, amount)},
            width, height)
    finally:
        blurred.release()


def portrait_ai(backend, source, strength, mask=None):
    """Blur only pixels outside the on-device ML Kit foreground mask."""
    import portrait_ai as segmentation
    width, height = backend.size(source)
    amount = max(0.0, min(1.0, float(strength)))
    if amount <= 0.001:
        return backend.resize(source, width, height, True), mask
    owned_mask = mask is None
    if mask is None:
        mask = segmentation.segment(source)
    blurred = _Chain(backend, source)
    try:
        small_w, small_h = max(2, width // 2), max(2, height // 2)
        blurred.downscale(small_w, small_h)
        radius = 0.045 + 0.115 * amount
        _blur(backend, blurred, radius)
        _blur(backend, blurred, radius * 0.8)
        blurred.to(backend.resize(blurred.image, width, height, True))
        output = backend.shade(
            shaders.PORTRAIT_AI, [source, blurred.image, mask],
            {"uFeather": (0.18, amount)}, width, height)
        return output, mask
    except BaseException:
        if owned_mask and mask is not None and not mask.isRecycled():
            mask.recycle()
        raise
    finally:
        blurred.release()


# ---- upscale ----

def upscale_size(width, height):
    factor = min(UPSCALE_MAX_FACTOR, float(UPSCALE_SIDE) / max(width, height))
    if factor <= 1.0:
        return width, height
    return int(round(width * factor)), int(round(height * factor))


def upscale(backend, source, p):
    width, height = backend.size(source)
    out_w, out_h = upscale_size(width, height)
    chain = _Chain(backend, source)
    # clean first, so that noise and JPEG blocks are not enlarged and sharpened
    chain.to(backend.shade(shaders.UPSCALE_CLEAN, [source],
                           {"uTexel": _texel(width, height), "uAmount": (p["clean"], 0.0)},
                           width, height))
    if (out_w, out_h) != (width, height):
        chain.to(backend.shade(shaders.UPSCALE_BICUBIC, [chain.image],
                               {"uTexel": _texel(width, height)}, out_w, out_h))
    # the softer the enlargement, the wider the edges to be tightened
    radius = max(1.0, 0.7 * out_w / width)
    chain.to(backend.shade(shaders.UPSCALE_SHARPEN, [chain.image],
                           {"uTexel": _texel(out_w, out_h), "uAmount": (p["sharp"], radius)},
                           out_w, out_h))
    return chain.image


def neural(backend, source, p):
    width, height = backend.size(source)
    out_w, out_h = upscale_size(width, height)
    small = _Chain(backend, source)
    if max(width, height) > NEURAL_INPUT_SIDE:
        small.downscale(*fit(width, height, NEURAL_INPUT_SIDE))
    try:
        result = backend.neural(small.image, out_w, out_h)
    finally:
        small.release()
    if p["mix"] >= 1.0:
        return result
    base = None
    try:
        # from the untouched source, so that SOFT keeps the detail of big photos
        if (out_w, out_h) == (width, height):
            base = backend.resize(source, out_w, out_h, True)
        else:
            base = backend.shade(shaders.UPSCALE_BICUBIC, [source],
                                 {"uTexel": _texel(width, height)}, out_w, out_h)
        return backend.mix(base, result, p["mix"])
    finally:
        backend.release(result)
        backend.release(base)


_ENGINES = {"neural": neural, "y2k": y2k, "vibe": vibe, "grade": grade, "upscale": upscale}


def run(effect_id, backend, source, mask=None):
    if effect_id.startswith("portrait_ai:"):
        try:
            strength = float(effect_id.split(":", 1)[1])
        except (TypeError, ValueError):
            raise ValueError("invalid AI Portrait strength")
        output, used_mask = portrait_ai(backend, source, strength, mask)
        if mask is None and used_mask is not None and not used_mask.isRecycled():
            used_mask.recycle()
        return output
    if effect_id.startswith("portrait:"):
        try:
            strength = float(effect_id.split(":", 1)[1])
        except (TypeError, ValueError):
            raise ValueError("invalid Portrait Lite strength")
        return portrait(backend, source, strength)
    profile, level = filters.split_id(effect_id)
    return _ENGINES[profile.engine](backend, source, profile.levels[level])

def run_chain(steps, backend, source, portrait_mask=None):
    """Render an ordered list of (effect_id, repeat) steps in one source pass."""
    current = source
    try:
        for effect_id, repeat in steps:
            for _ in range(max(1, min(12, int(repeat)))):
                mask = portrait_mask if effect_id.startswith("portrait_ai:") else None
                output = run(effect_id, backend, current, mask)
                if current is not source and current is not output:
                    backend.release(current)
                current = output
        return current
    except BaseException:
        if current is not source:
            backend.release(current)
        raise
