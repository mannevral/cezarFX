"""Stable compact codecs for edit chains stored in Telegram SavedFilterState floats.

The packed integers stay below 2**24, so IEEE-754 float fields preserve them
exactly. Video and audio use separate fields and namespaces.
"""
import zlib

import audio_fx
import filters

CODE_BASE = 5000000
CHAIN_BASE = 7000000
AUDIO_CHAIN_BASE = 1000000
MAX_CHAIN_STEPS = 2
MAX_AUDIO_CHAIN_STEPS = 1
MAX_VIDEO_CHAIN_STEPS = 4
SECOND_VIDEO_CHAIN_BASE = 12000000
AUDIO_CHAIN_V2_BASE = 2000000
MAX_REPEAT = 12
MAX_AUDIO_LEVEL = 5


def _video_effects():
    return tuple(
        filters.effect_id(profile.id, intensity.key)
        for profile in filters.all_profiles()
        if profile.id not in filters.PHOTO_ONLY
        for intensity in filters.INTENSITIES
    )


VIDEO_EFFECT_IDS = _video_effects()
VIDEO_EFFECT_INDEX = {effect: index + 1 for index, effect in enumerate(VIDEO_EFFECT_IDS)}
EFFECT_BY_CODE = {
    CODE_BASE + zlib.crc32(effect.encode()) % 1000000: effect
    for effect in VIDEO_EFFECT_IDS
}
if len(EFFECT_BY_CODE) != len(VIDEO_EFFECT_IDS):
    raise ValueError("visual effect code collision")
CODE_BY_EFFECT = {effect: code for code, effect in EFFECT_BY_CODE.items()}

LEGACY_AUDIO_EFFECT_IDS = (
    "telephone", "radio", "bad_mic", "muffled", "underwater", "megaphone",
    "bitcrush", "lofi", "overdrive", "static", "robot", "echo", "small_room",
    "cave", "vinyl", "voice_feminine", "voice_masculine", "voice_child", "voice_deep",
)
AUDIO_EFFECT_IDS = ("telephone", "shakal")  # keep v2 numeric IDs stable
AUDIO_EFFECT_INDEX = {effect: index + 1 for index, effect in enumerate(AUDIO_EFFECT_IDS)}


def _steps(chain, maximum=MAX_CHAIN_STEPS):
    result = tuple((str(effect), max(1, min(MAX_REPEAT, int(repeat))))
                   for effect, repeat in chain)
    if len(result) > maximum:
        raise ValueError("chain supports at most %d effects" % maximum)
    return result


def encode_video_chain(chain):
    steps = _steps(chain)
    if not steps:
        return None
    if len(steps) == 1 and steps[0][1] == 1:
        return CODE_BY_EFFECT[steps[0][0]]
    first, first_repeat = steps[0]
    second, second_repeat = steps[1] if len(steps) == 2 else (None, 1)
    first_index = VIDEO_EFFECT_INDEX[first]
    second_index = VIDEO_EFFECT_INDEX[second] if second is not None else 0
    payload = (first_index << 15) | ((first_repeat - 1) << 11) | (second_index << 4)
    if second is not None:
        payload |= second_repeat - 1
    return CHAIN_BASE + payload


def decode_video_chain(value):
    code = int(value)
    single = EFFECT_BY_CODE.get(code)
    if single is not None:
        return ((single, 1),)
    payload = code - CHAIN_BASE
    if payload < 0:
        return ()
    first_index = (payload >> 15) & 0x7f
    first_repeat = ((payload >> 11) & 0x0f) + 1
    second_index = (payload >> 4) & 0x7f
    second_repeat = (payload & 0x0f) + 1
    if first_index < 1 or first_index > len(VIDEO_EFFECT_IDS):
        return ()
    result = [(VIDEO_EFFECT_IDS[first_index - 1], first_repeat)]
    if second_index:
        if second_index > len(VIDEO_EFFECT_IDS):
            return ()
        result.append((VIDEO_EFFECT_IDS[second_index - 1], second_repeat))
    return tuple(result)


def _encode_video_pair(steps, second=False):
    if not steps:
        return None
    if len(steps) == 1 and steps[0][1] == 1 and not second:
        return CODE_BY_EFFECT[steps[0][0]]
    first, first_repeat = steps[0]
    second_effect, second_repeat = steps[1] if len(steps) == 2 else (None, 1)
    first_index = VIDEO_EFFECT_INDEX[first]
    second_index = VIDEO_EFFECT_INDEX[second_effect] if second_effect is not None else 0
    payload = (first_index << 15) | ((first_repeat - 1) << 11) | (second_index << 4)
    if second_effect is not None:
        payload |= second_repeat - 1
    return (SECOND_VIDEO_CHAIN_BASE if second else CHAIN_BASE) + payload


def encode_video_chain_parts(chain):
    steps = _steps(chain, MAX_VIDEO_CHAIN_STEPS)
    if not steps:
        return None, None
    first = _encode_video_pair(steps[:2])
    second = _encode_video_pair(steps[2:], second=True) if len(steps) > 2 else None
    return first, second


def decode_video_chain_parts(first_value, second_value=0.15):
    result = list(decode_video_chain(first_value))
    payload = int(second_value) - SECOND_VIDEO_CHAIN_BASE
    if payload < 0:
        return tuple(result)
    first_index = (payload >> 15) & 0x7f
    first_repeat = ((payload >> 11) & 0x0f) + 1
    second_index = (payload >> 4) & 0x7f
    second_repeat = (payload & 0x0f) + 1
    if first_index < 1 or first_index > len(VIDEO_EFFECT_IDS):
        return tuple(result)
    result.append((VIDEO_EFFECT_IDS[first_index - 1], first_repeat))
    if second_index:
        if second_index > len(VIDEO_EFFECT_IDS):
            return tuple(result[:-1])
        result.append((VIDEO_EFFECT_IDS[second_index - 1], second_repeat))
    return tuple(result)


def encode_audio_chain(chain):
    """Pack one audio preset and its 1..5 intensity grade into float-safe fields."""
    steps = tuple((str(effect), max(1, min(MAX_AUDIO_LEVEL, int(level))))
                  for effect, level in chain)
    if len(steps) > MAX_AUDIO_CHAIN_STEPS:
        raise ValueError("Audio FX supports one effect at a time")
    if not steps:
        return 0.35, 0.5, 0.5
    payload = len(steps)
    shift = 3
    for effect, level in steps:
        if effect not in AUDIO_EFFECT_INDEX or effect not in audio_fx.PRESETS:
            raise ValueError("unknown audio effect: " + effect)
        payload |= AUDIO_EFFECT_INDEX[effect] << shift
        shift += 5
        payload |= (level - 1) << shift
        shift += 4
    chunks = (payload & 0xffff, (payload >> 16) & 0xffff, (payload >> 32) & 0xffff)
    return (float(AUDIO_CHAIN_V2_BASE + chunks[0]),
            float(chunks[1]), float(chunks[2]))

def decode_audio_chain(value, point=None):
    code = int(value)
    if code >= AUDIO_CHAIN_V2_BASE:
        if point is None:
            return ()
        payload = ((code - AUDIO_CHAIN_V2_BASE)
                   | (int(point.x) << 16)
                   | (int(point.y) << 32))
        count = payload & 0x7
        if count < 1 or count > MAX_AUDIO_CHAIN_STEPS:
            return ()
        result = []
        shift = 3
        for _ in range(count):
            index = (payload >> shift) & 0x1f
            shift += 5
            repeat = ((payload >> shift) & 0x0f) + 1
            shift += 4
            if index < 1 or index > len(AUDIO_EFFECT_IDS) or repeat > MAX_AUDIO_LEVEL:
                return ()
            effect_id = AUDIO_EFFECT_IDS[index - 1]
            if effect_id not in audio_fx.PRESETS:
                return ()
            result.append((effect_id, repeat))
        return tuple(result)

    # Backward compatibility with 2.4.x / 2.5.0 two-effect encoding.
    payload = code - AUDIO_CHAIN_BASE
    if payload < 0:
        return ()
    first_index = (payload >> 13) & 0x1f
    first_repeat = ((payload >> 9) & 0x0f) + 1
    second_index = (payload >> 4) & 0x1f
    second_repeat = (payload & 0x0f) + 1
    if first_index < 1 or first_index > len(LEGACY_AUDIO_EFFECT_IDS):
        return ()
    first_effect = LEGACY_AUDIO_EFFECT_IDS[first_index - 1]
    if first_effect not in audio_fx.PRESETS:
        return ()
    result = [(first_effect, max(1, min(MAX_AUDIO_LEVEL, first_repeat)))]
    if second_index:
        if second_index > len(LEGACY_AUDIO_EFFECT_IDS):
            return ()
        second_effect = LEGACY_AUDIO_EFFECT_IDS[second_index - 1]
        if second_effect not in audio_fx.PRESETS:
            return tuple(result)
        result.append((second_effect, max(1, min(MAX_AUDIO_LEVEL, second_repeat))))
    return tuple(result)
