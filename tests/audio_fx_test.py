"""Host-side tests for the pure PCM DSP module."""
import struct
import unittest

import audio_fx


class AudioFxTest(unittest.TestCase):
    def tone(self, seconds=0.25, rate=16000):
        values = [int(9000 * __import__("math").sin(2 * __import__("math").pi * 220 * i / rate))
                  for i in range(int(seconds * rate))]
        return struct.pack("<%dh" % len(values), *values)

    def test_all_presets_preserve_pcm_frame_count(self):
        source = self.tone()
        for name in audio_fx.PRESETS:
            with self.subTest(name=name):
                output = audio_fx.apply_effect(source, 16000, 1, name, intensity=0.7)
                self.assertEqual(len(source), len(output))

    def test_repeat_and_chain(self):
        source = self.tone()
        once = audio_fx.apply_effect(source, 16000, 1, "telephone")
        twice = audio_fx.apply_effect(source, 16000, 1, "telephone", repeat=2)
        self.assertEqual(len(source), len(twice))
        self.assertNotEqual(once, twice)
        chain = audio_fx.apply_chain(source, 16000, 1,
                                     [("telephone", 0.8, 1), ("echo", 0.5, 2)])
        self.assertEqual(len(source), len(chain))

    def test_repeat_limit_includes_twelve(self):
        source = self.tone()
        eight = audio_fx.apply_effect(source, 16000, 1, "telephone", repeat=8)
        twelve = audio_fx.apply_effect(source, 16000, 1, "telephone", repeat=12)
        self.assertEqual(len(source), len(twelve))
        self.assertNotEqual(eight, twelve)

    def test_stereo_frame_alignment(self):
        source = struct.pack("<8h", 100, -100, 200, -200, 300, -300, 400, -400)
        output = audio_fx.apply_effect(source, 16000, 2, "radio")
        self.assertEqual(len(source), len(output))

    def test_stream_processor_keeps_chunk_sizes_and_history(self):
        source = self.tone(seconds=0.8, rate=16000)
        processor = audio_fx.AudioStreamProcessor([("echo", 1)], 16000, 1)
        chunks = [source[i:i + 2048] for i in range(0, len(source), 2048)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))
        self.assertGreater(processor.total_frames, 0)
        self.assertTrue(processor.history)

    def test_realtime_processor_is_chunk_safe_and_changes_audio(self):
        source = self.tone(seconds=0.4, rate=16000)
        processor = audio_fx.AudioStreamProcessor(
            [("telephone", 1), ("echo", 1), ("voice_feminine", 1)], 16000, 1,
            realtime=True)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(source, output)
        self.assertEqual(6400, processor.total_frames)

    def test_live_voice_processor_buffers_pitch_windows_without_changing_length(self):
        source = self.tone(seconds=0.4, rate=16000)
        processor = audio_fx.AudioStreamProcessor(
            [("voice_feminine", 1)], 16000, 1, realtime=True, voice_buffering=True)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))
        self.assertTrue(any(output))
        self.assertGreater(processor.total_frames, 0)

    def test_stream_processor_voice_chain(self):
        source = self.tone(seconds=0.3, rate=16000)
        processor = audio_fx.AudioStreamProcessor(
            [("voice_feminine", 1), ("radio", 1)], 16000, 1)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))

    def test_voice_pitch_changes_pitch_without_changing_duration(self):
        source = self.tone(seconds=0.25, rate=16000)
        output = audio_fx.apply_effect(source, 16000, 1, "voice_child")
        original = struct.unpack("<%dh" % (len(source) // 2), source)
        shifted = struct.unpack("<%dh" % (len(output) // 2), output)

        def estimate(samples):
            start, end = 400, len(samples) - 400
            crossings = sum(1 for a, b in zip(samples[start:end - 1], samples[start + 1:end])
                            if a <= 0 < b)
            return crossings * 16000.0 / (end - start)

        self.assertEqual(len(source), len(output))
        self.assertGreater(estimate(shifted), estimate(original) * 1.25)

    def test_process_samples_supports_shortbuffer_layout(self):
        source = struct.unpack("<8h", struct.pack("<8h", 1000, -1000, 2000, -2000,
                                                  3000, -3000, 4000, -4000))
        processor = audio_fx.AudioStreamProcessor([("overdrive", 1)], 16000, 2,
                                                  realtime=True)
        output = processor.process_samples(source)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(tuple(source), tuple(output))

    def test_invalid_pcm_rejected(self):
        with self.assertRaises(ValueError):
            audio_fx.apply_effect(b"\x00", 16000, 1, "telephone")


if __name__ == "__main__":
    unittest.main()
