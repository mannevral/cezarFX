"""Ordered effect chains shared by photo, video and audio editors."""

from collections import namedtuple

EffectStep = namedtuple("EffectStep", "effect_id repeat")

MAX_REPEAT = 12

def normalize_step(effect_id, repeat=1):
    if not effect_id or not isinstance(effect_id, str):
        raise ValueError("effect_id must be a non-empty string")
    return EffectStep(effect_id, max(1, min(MAX_REPEAT, int(repeat))))

def normalize_chain(steps):
    result = []
    for step in steps or ():
        if isinstance(step, EffectStep):
            result.append(normalize_step(step.effect_id, step.repeat))
        else:
            result.append(normalize_step(step[0], step[1] if len(step) > 1 else 1))
    return tuple(result)

def encode_chain(steps):
    """Stable compact representation suitable for an edit record."""
    return "|".join("%s*%d" % (step.effect_id, step.repeat)
                    for step in normalize_chain(steps))

def decode_chain(value):
    if not value:
        return ()
    result = []
    for token in value.split("|"):
        effect_id, marker, count = token.rpartition("*")
        result.append(normalize_step(effect_id if marker else token,
                                     int(count) if marker else 1))
    return tuple(result)

def apply_photo_chain(engine, backend, source, steps):
    """Apply ordered image effects; each pass consumes the previous output."""
    current = source
    owned = []
    try:
        for step in normalize_chain(steps):
            for _ in range(step.repeat):
                output = engine.run(step.effect_id, backend, current)
                if current is not source and current is not output:
                    backend.release(current)
                current = output
                owned.append(output)
        return current
    except BaseException:
        for image in owned:
            if image is not current:
                backend.release(image)
        raise

def apply_audio_chain(engine, pcm, sample_rate, channels, steps):
    """Apply independent audio effects in exactly the chosen order."""
    result = pcm
    for step in normalize_chain(steps):
        result = engine.apply_effect(result, sample_rate, channels,
                                     step.effect_id, repeat=step.repeat)
    return result
