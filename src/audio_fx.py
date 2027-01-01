"""ČEZAR FX audio DSP primitives.

Input/output: interleaved signed PCM16 little-endian bytes. No third-party
libraries; intended for the plugin's Android Python runtime. This module is
independent from the video-frame shader path. The media pipeline must decode,
process, encode AAC and mux the resulting track before these effects reach an
exported video.
"""

import math
import struct


MAX_AUDIO_CHAIN_STEPS = 1


PRESETS = {
    "telephone": "Телефон",
    "shakal": "Шакал звука",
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
        if effect_id == "telephone":
            band = _highpass(_lowpass(mono, sample_rate, 3400), sample_rate, 300)
            mono = [a * (1.0 - amount) + b * amount for a, b in zip(mono, band)]
            drive = 1.0 + 1.8 * amount
            mono = [32767.0 * math.tanh((x / 32767.0) * drive) for x in mono]
        elif effect_id == "shakal":
            # Deliberately ugly meme-grade digital degradation:
            # sample-rate reduction, coarse quantisation and hard clipping.
            cutoff = 7800.0 - 5900.0 * amount
            mono = _lowpass(mono, sample_rate, cutoff)
            hold_every = max(1, int(round(1.0 + 8.0 * amount)))
            held = []
            last = 0.0
            for index, value in enumerate(mono):
                if index % hold_every == 0:
                    last = value
                held.append(last)
            step = 24.0 + 1900.0 * amount * amount
            drive = 1.0 + 15.0 * amount
            ceiling = 30000.0 - 12000.0 * amount
            crushed = []
            for value in held:
                value *= drive
                value = max(-ceiling, min(ceiling, value))
                crushed.append(round(value / step) * step)
            mono = crushed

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
        self.chain = tuple((str(effect), max(1, min(5, int(level))))
                           for effect, level in chain)
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.seed = int(seed)
        self.realtime = bool(realtime)
        self.voice_buffering = False
        self.voice_block_frames = max(1024, int(self.sample_rate * 0.05))
        self.voice_input = []
        self.voice_output = []
        self.input_gain = 1.0
        self.stream_states = []
        for effect_id, level in self.chain:
            self.stream_states.append({
                "effect": effect_id, "intensity": level / 5.0, "lp": {},
                "noise": self.seed, "delay": None, "delay_pos": 0,
                "hold": 0.0, "hold_counter": 0,
            })
        self.total_frames = 0
        self.history = b""
        self.history_frames = int(self.sample_rate * 0.06) if self.chain else 0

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
        amount = state["intensity"]
        if effect == "telephone":
            top = self._stream_lowpass(values, 3400.0, state, "top")
            bottom = self._stream_lowpass(top, 300.0, state, "bottom")
            band = [a - b for a, b in zip(top, bottom)]
            mixed = [a * (1.0 - amount) + b * amount for a, b in zip(values, band)]
            drive = 1.0 + 1.8 * amount
            return [32767.0 * math.tanh((x / 32767.0) * drive) for x in mixed]
        if effect == "shakal":
            filtered = self._stream_lowpass(values, 7800.0 - 5900.0 * amount,
                                            state, "shakal_low")
            hold_every = max(1, int(round(1.0 + 8.0 * amount)))
            step = 24.0 + 1900.0 * amount * amount
            drive = 1.0 + 15.0 * amount
            ceiling = 30000.0 - 12000.0 * amount
            output = []
            held = state["hold"]
            counter = state["hold_counter"]
            for value in filtered:
                if counter <= 0:
                    held = value
                    counter = hold_every
                counter -= 1
                value = max(-ceiling, min(ceiling, held * drive))
                output.append(round(value / step) * step)
            state["hold"], state["hold_counter"] = held, counter
            return output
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
        for index, (effect_id, level) in enumerate(self.chain):
            result = apply_effect(
                result, self.sample_rate, self.channels, effect_id,
                intensity=level / 5.0, repeat=1,
                seed=_lcg_advance(self.seed + index * 7919, history_start))
        if self.history_frames:
            self.history = (self.history + pcm)[-self.history_frames * frame_bytes:]
        else:
            self.history = b""
        self.total_frames += frames
        return result[-len(pcm):]
