"""ČEZAR FX audio DSP primitives.

Input/output: interleaved signed PCM16 little-endian bytes. No third-party
libraries; intended for the plugin's Android Python runtime. This module is
independent from the video-frame shader path. The media pipeline must decode,
process, encode AAC and mux the resulting track before these effects reach an
exported video.
"""

import math
import struct


MAX_AUDIO_CHAIN_STEPS = 5


PRESETS = {
    "telephone": "Telephone",
    "radio": "Radio 80s",
    "bad_mic": "Bad microphone",
    "muffled": "Muffled / behind a wall",
    "underwater": "Underwater",
    "megaphone": "Megaphone",
    "bitcrush": "8-bit",
    "lofi": "Low bitrate",
    "overdrive": "Overdrive",
    "static": "Static / crackle",
    "robot": "Robot",
    "echo": "Echo",
    "small_room": "Small room",
    "cave": "Cave reverb",
    "vinyl": "Vinyl noise",
    "voice_feminine": "Voice: feminine",
    "voice_masculine": "Voice: masculine",
    "voice_child": "Voice: child",
    "voice_deep": "Voice: deep",
}


def _lcg_advance(seed, steps):
    """Jump the deterministic 31-bit noise generator forward without iterating."""
    modulus = 0x80000000
    multiplier, increment = 1103515245, 12345
    acc_multiplier, acc_increment = 1, 0
    current_multiplier, current_increment = multiplier, increment
    steps = max(0, int(steps))
    while steps:
        if steps & 1:
            acc_multiplier = (acc_multiplier * current_multiplier) % modulus
            acc_increment = (acc_increment * current_multiplier + current_increment) % modulus
        current_increment = (current_multiplier + 1) * current_increment % modulus
        current_multiplier = current_multiplier * current_multiplier % modulus
        steps >>= 1
    return (acc_multiplier * (int(seed) & 0x7fffffff) + acc_increment) % modulus


def _clamp(value):
    return max(-32768, min(32767, int(value)))


def _decode(pcm, channels):
    if channels not in (1, 2):
        raise ValueError("channels must be 1 or 2")
    if len(pcm) % (2 * channels):
        raise ValueError("PCM16 buffer has an incomplete frame")
    count = len(pcm) // 2
    return list(struct.unpack("<%dh" % count, pcm))


def _encode(samples):
    return struct.pack("<%dh" % len(samples), *[_clamp(x) for x in samples])


def _frame_mono(samples, channels):
    if channels == 1:
        return samples[:]
    return [(samples[i] + samples[i + 1]) * 0.5
            for i in range(0, len(samples), 2)]


def _mix_mono(samples, mono, channels):
    if channels == 1:
        return mono
    out = []
    for value in mono:
        out.extend((value, value))
    return out


def _lowpass(signal, rate, cutoff):
    cutoff = max(40.0, min(rate * 0.45, cutoff))
    alpha = 1.0 - math.exp(-2.0 * math.pi * cutoff / rate)
    out, state = [], 0.0
    for value in signal:
        state += alpha * (value - state)
        out.append(state)
    return out


def _highpass(signal, rate, cutoff):
    low = _lowpass(signal, rate, cutoff)
    return [a - b for a, b in zip(signal, low)]


def _delay(signal, rate, seconds, feedback, wet):
    delay = max(1, int(rate * seconds))
    out = signal[:]
    for i in range(delay, len(signal)):
        echo = out[i - delay]
        out[i] += echo * feedback * wet
    return out


def _pitch_formant(signal, rate, semitones, formant_tilt):
    """Granular pitch shift with fixed duration and a formant-tilt EQ."""
    ratio = 2.0 ** (float(semitones) / 12.0)
    grain = max(256, int(rate * 0.045))
    hop = max(64, grain // 4)
    half = grain // 2
    out = [0.0] * len(signal)
    weights = [0.0] * len(signal)
    length = len(signal)
    period = max(1, 2 * (length - 1))
    center = 0
    while center < length:
        # Center the resampling map so upward shifts do not run out of source
        # samples near the end of a streaming chunk. Mirror padding avoids a
        # hard discontinuity at the two finite buffer boundaries.
        src_center = int((center - length * 0.5) * ratio + length * 0.5)
        start = center - half
        for k in range(grain):
            dst = start + k
            src = src_center - half + int(k * ratio)
            if 0 <= dst < length:
                src %= period
                if src >= length:
                    src = period - src
                window = 0.5 - 0.5 * math.cos(2.0 * math.pi * k / max(1, grain - 1))
                out[dst] += signal[src] * window
                weights[dst] += window
        center += hop
    shifted = [out[i] / weights[i] if weights[i] > 1e-6 else signal[i]
               for i in range(len(signal))]
    if formant_tilt > 0:
        bright = _highpass(shifted, rate, 900.0)
        shifted = [a + formant_tilt * b for a, b in zip(shifted, bright)]
    elif formant_tilt < 0:
        dark = _lowpass(shifted, rate, 2600.0)
        shifted = [a + (-formant_tilt) * (b - a) for a, b in zip(shifted, dark)]
    return shifted


def _reverb(signal, rate, wet, room):
    out = signal[:]
    # Short, decorrelated taps approximate a compact Schroeder-style tail.
    taps = (0.029, 0.041, 0.053, 0.071) if room else (0.083, 0.127, 0.181, 0.239)
    gains = (0.32, 0.24, 0.17, 0.11) if room else (0.48, 0.36, 0.27, 0.18)
    for seconds, gain in zip(taps, gains):
        shift = max(1, int(rate * seconds))
        amount = wet * gain
        for i in range(shift, len(signal)):
            out[i] += signal[i - shift] * amount
    return out


def apply_effect(pcm, sample_rate, channels, effect_id, intensity=1.0,
                 repeat=1, seed=19):
    """Apply one named effect repeatedly to PCM16; return PCM16 bytes.

    intensity is clamped to 0..1. repeat is 1..12. Effects are deterministic.
    """
    if sample_rate < 8000 or sample_rate > 192000:
        raise ValueError("unsupported sample rate")
    if effect_id not in PRESETS:
        raise ValueError("unknown audio effect: " + str(effect_id))
    amount = max(0.0, min(1.0, float(intensity)))
    repeat = max(1, min(12, int(repeat)))
    source = _decode(pcm, channels)
    original_peak = max([abs(x) for x in source] or [1])

    for _ in range(repeat):
        mono = _frame_mono(source, channels)
        if effect_id in ("telephone", "radio", "megaphone"):
            low, high = (300, 3400) if effect_id == "telephone" else (
                (420, 2900) if effect_id == "radio" else (500, 2600))
            band = _highpass(_lowpass(mono, sample_rate, high), sample_rate, low)
            if effect_id == "radio":
                band = [x * 1.18 for x in band]
            elif effect_id == "megaphone":
                band = [x * 1.45 for x in band]
            mono = [a * (1.0 - amount) + b * amount for a, b in zip(mono, band)]
        elif effect_id in ("bad_mic", "muffled", "underwater"):
            cutoff = {"bad_mic": 2400, "muffled": 850, "underwater": 520}[effect_id]
            filtered = _lowpass(mono, sample_rate, cutoff * (1.0 - 0.45 * amount))
            mono = [a * (1.0 - amount) + b * amount for a, b in zip(mono, filtered)]
            if effect_id == "underwater":
                wobble = 1.0 + 0.12 * amount * math.sin(2 * math.pi * 0.7 / sample_rate)
                mono = [x * wobble for x in mono]
        elif effect_id == "bitcrush":
            bits = int(round(16 - 10 * amount))
            step = float(1 << max(0, 16 - bits))
            mono = [round(x / step) * step for x in mono]
        elif effect_id == "lofi":
            # Band limiting plus quantisation approximates a heavily compressed source.
            mono = _lowpass(mono, sample_rate, 5200 - 3900 * amount)
            step = 1.0 + 255.0 * amount
            mono = [round(x / step) * step for x in mono]
        elif effect_id == "overdrive":
            drive = 1.0 + 14.0 * amount
            mono = [32767.0 * math.tanh((x / 32767.0) * drive) for x in mono]
        elif effect_id == "static":
            # Deterministic pseudo-random crackle/noise; no global RNG state.
            state = int(seed) & 0x7fffffff
            mixed = []
            for x in mono:
                state = (1103515245 * state + 12345) & 0x7fffffff
                noise = ((state / 1073741823.5) - 1.0) * 9500.0 * amount
                mixed.append(x * (1.0 - 0.08 * amount) + noise)
            mono = mixed
        elif effect_id == "robot":
            # Ring modulation, intentionally robotic rather than a claimed gender changer.
            mono = [x * (0.35 + 0.65 * math.sin(2 * math.pi * 42 * i / sample_rate))
                    for i, x in enumerate(mono)]
            mono = [x * (1.0 - 0.65 * amount) + y * (0.65 * amount)
                    for x, y in zip(_frame_mono(source, channels), mono)]
        elif effect_id == "echo":
            mono = _delay(mono, sample_rate, 0.19 + 0.20 * amount,
                          0.45 + 0.20 * amount, 0.65 * amount)
        elif effect_id in ("small_room", "cave"):
            mono = _reverb(mono, sample_rate, 0.75 * amount, effect_id == "small_room")
        elif effect_id in ("voice_feminine", "voice_masculine", "voice_child", "voice_deep"):
            semitones, tilt = {
                "voice_feminine": (7.0, 0.62),
                "voice_masculine": (-7.0, -0.52),
                "voice_child": (10.0, 0.78),
                "voice_deep": (-9.0, -0.68),
            }[effect_id]
            mono = _pitch_formant(mono, sample_rate, semitones * amount, tilt * amount)
        elif effect_id == "vinyl":
            state = int(seed) & 0x7fffffff
            noisy = []
            for x in mono:
                state = (1103515245 * state + 12345) & 0x7fffffff
                noise = ((state / 1073741823.5) - 1.0) * 900.0 * amount
                noisy.append(x * (1.0 - 0.04 * amount) + noise)
            mono = noisy
            mono = _lowpass(mono, sample_rate, 10500 - 2500 * amount)

        source = _mix_mono(source, mono, channels)
        # Keep a sensible headroom after repeated processing.
        peak = max([abs(x) for x in source] or [1])
        if peak > 32767:
            scale = 32767.0 / peak
            source = [x * scale for x in source]

    return _encode(source)


def apply_chain(pcm, sample_rate, channels, chain):
    """Apply [(effect_id, intensity, repeat), ...] in user-selected order."""
    result = pcm
    for effect_id, intensity, repeat in chain:
        result = apply_effect(result, sample_rate, channels, effect_id,
                              intensity=intensity, repeat=repeat)
    return result



class AudioStreamProcessor:
    """Chunk-safe PCM processor for decoded audio and Java ShortBuffer sample arrays.

    A raw overlap window is retained so filters, echoes and reverbs have enough
    pre-roll at each codec chunk boundary. Output duration and channel layout
    are unchanged. The overlap is raw input, not already processed audio.
    """

    def __init__(self, chain, sample_rate=44100, channels=2, seed=19,
                 realtime=False, voice_buffering=False):
        self.chain = tuple((str(effect), max(1, min(12, int(repeat))))
                           for effect, repeat in chain)
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.seed = int(seed)
        self.realtime = bool(realtime)
        self.voice_buffering = bool(voice_buffering and any(
            effect in ("voice_feminine", "voice_masculine", "voice_child", "voice_deep")
            for effect, _repeat in self.chain))
        self.voice_block_frames = max(1024, int(self.sample_rate * 0.05))
        self.voice_input = []
        self.voice_output = []
        self.input_gain = 1.0
        self.stream_states = []
        for effect_id, repeat in self.chain:
            for _ in range(repeat):
                self.stream_states.append({"effect": effect_id, "lp": {}, "noise": self.seed,
                                           "delay": None, "delay_pos": 0})
        self.total_frames = 0
        self.history = b""
        context = 0.0
        for effect_id, _repeat in self.chain:
            context = max(context, {
                "telephone": 0.06, "radio": 0.06, "bad_mic": 0.06,
                "muffled": 0.06, "underwater": 0.06, "megaphone": 0.06,
                "robot": 0.04, "echo": 0.42, "small_room": 0.26,
                "cave": 0.42, "voice_feminine": 0.10,
                "voice_masculine": 0.10, "voice_child": 0.10,
                "voice_deep": 0.10,
            }.get(effect_id, 0.0))
        self.history_frames = min(int(self.sample_rate * context), 18522)

    def _stream_lowpass(self, values, cutoff, state, key):
        alpha = 1.0 - math.exp(-2.0 * math.pi *
                               max(40.0, min(self.sample_rate * 0.45, cutoff)) /
                               self.sample_rate)
        previous = state["lp"].get(key, 0.0)
        output = []
        for value in values:
            previous += alpha * (value - previous)
            output.append(previous)
        state["lp"][key] = previous
        return output

    def _stream_effect(self, values, state):
        effect = state["effect"]
        rate = self.sample_rate
        amount = 1.0
        if effect in ("telephone", "radio", "megaphone"):
            low, high = (300, 3400) if effect == "telephone" else (
                (420, 2900) if effect == "radio" else (500, 2600))
            top = self._stream_lowpass(values, high, state, "top")
            bottom = self._stream_lowpass(top, low, state, "bottom")
            band = [a - b for a, b in zip(top, bottom)]
            if effect == "radio":
                band = [x * 1.28 for x in band]
            elif effect == "megaphone":
                band = [x * 1.75 for x in band]
            return band
        if effect in ("bad_mic", "muffled", "underwater"):
            cutoff = {"bad_mic": 1900, "muffled": 700, "underwater": 430}[effect]
            filtered = self._stream_lowpass(values, cutoff, state, "low")
            if effect == "underwater":
                return [x * (1.0 + 0.18 * math.sin(
                    2.0 * math.pi * 0.7 * (self.total_frames + i) / rate))
                    for i, x in enumerate(filtered)]
            return filtered
        if effect == "bitcrush":
            step = 64.0
            return [round(x / step) * step for x in values]
        if effect == "lofi":
            filtered = self._stream_lowpass(values, 1600, state, "low")
            return [round(x / 180.0) * 180.0 for x in filtered]
        if effect == "overdrive":
            return [32767.0 * math.tanh((x / 32767.0) * 18.0) for x in values]
        if effect in ("static", "vinyl"):
            noise = state["noise"]
            scale = 14500.0 if effect == "static" else 2600.0
            result = []
            for value in values:
                noise = (1103515245 * noise + 12345) & 0x7fffffff
                sample = ((noise / 1073741823.5) - 1.0) * scale
                result.append(value * (0.90 if effect == "static" else 0.97) + sample)
            state["noise"] = noise
            if effect == "vinyl":
                return self._stream_lowpass(result, 7600, state, "vinyl")
            return result
        if effect == "robot":
            return [x * math.sin(2.0 * math.pi * 48.0 *
                                 (self.total_frames + i) / rate)
                    for i, x in enumerate(values)]
        if effect in ("echo", "small_room", "cave"):
            if effect == "echo":
                taps = ((0.24, 0.72),)
                max_seconds = 0.24
            elif effect == "small_room":
                taps = ((0.029, 0.48), (0.041, 0.36), (0.053, 0.25), (0.071, 0.17))
                max_seconds = 0.071
            else:
                taps = ((0.083, 0.62), (0.127, 0.48), (0.181, 0.34), (0.239, 0.24))
                max_seconds = 0.239
            size = max(1, int(rate * max_seconds) + 1)
            if state["delay"] is None:
                state["delay"] = [0.0] * size
                state["delay_pos"] = 0
            delay = state["delay"]
            position = state["delay_pos"]
            output = []
            shifts = [(max(1, int(rate * seconds)), gain) for seconds, gain in taps]
            for sample in values:
                wet = 0.0
                for shift, gain in shifts:
                    wet += delay[(position - shift) % size] * gain
                result = sample + wet
                output.append(result)
                delay[position] = result
                position = (position + 1) % size
            state["delay_pos"] = position
            return output
        if effect in ("voice_feminine", "voice_masculine", "voice_child", "voice_deep"):
            semitones, tilt = {
                "voice_feminine": (7.0, 0.62),
                "voice_masculine": (-7.0, -0.52),
                "voice_child": (10.0, 0.78),
                "voice_deep": (-9.0, -0.68),
            }[effect]
            shifted = _pitch_formant(values, rate, semitones, tilt)
            return shifted
        return values

    def _apply_stream_chain(self, mono):
        for state in self.stream_states:
            mono = self._stream_effect(mono, state)
        peak = max([abs(x) for x in mono] or [1])
        if peak > 32767:
            scale = 32767.0 / peak
            mono = [x * scale for x in mono]
        self.total_frames += len(mono)
        return mono

    def _process_realtime(self, pcm):
        frame_bytes = 2 * self.channels
        if len(pcm) % frame_bytes:
            raise ValueError("PCM chunk ends in a partial audio frame")
        samples = _decode(pcm, self.channels)
        if self.input_gain != 1.0:
            samples = [sample * self.input_gain for sample in samples]
        mono = _frame_mono(samples, self.channels)
        if self.voice_buffering:
            requested = len(mono)
            self.voice_input.extend(mono)
            block = self.voice_block_frames
            while len(self.voice_input) >= block:
                current = self.voice_input[:block]
                del self.voice_input[:block]
                self.voice_output.extend(self._apply_stream_chain(current))
            output_mono = self.voice_output[:requested]
            del self.voice_output[:len(output_mono)]
            if len(output_mono) < requested:
                output_mono.extend([0.0] * (requested - len(output_mono)))
            mono = output_mono
        else:
            mono = self._apply_stream_chain(mono)
        return _encode(_mix_mono(samples, mono, self.channels))

    def process_samples(self, samples):
        """Process signed PCM16 samples from a Java ShortBuffer."""
        values = [int(value) for value in samples]
        usable = len(values) - (len(values) % self.channels)
        if usable <= 0 or not self.chain:
            return values
        pcm = struct.pack("<%dh" % usable, *values[:usable])
        output = self.process_pcm(pcm)
        processed = list(struct.unpack("<%dh" % (len(output) // 2), output))
        return processed + values[usable:]

    def process_pcm(self, pcm):
        if not self.chain or not pcm:
            return pcm
        if self.realtime:
            return self._process_realtime(pcm)
        frame_bytes = 2 * self.channels
        if len(pcm) % frame_bytes:
            raise ValueError("PCM chunk ends in a partial audio frame")
        frames = len(pcm) // frame_bytes
        if self.input_gain != 1.0:
            samples = struct.unpack("<%dh" % (len(pcm) // 2), pcm)
            pcm = _encode([sample * self.input_gain for sample in samples])
        combined = self.history + pcm
        history_frames = len(self.history) // frame_bytes
        history_start = max(0, self.total_frames - history_frames)
        result = combined
        for index, (effect_id, repeat) in enumerate(self.chain):
            result = apply_effect(
                result, self.sample_rate, self.channels, effect_id,
                intensity=1.0, repeat=repeat,
                seed=_lcg_advance(self.seed + index * 7919, history_start))
        if self.history_frames:
            self.history = (self.history + pcm)[-self.history_frames * frame_bytes:]
        else:
            self.history = b""
        self.total_frames += frames
        return result[-len(pcm):]
