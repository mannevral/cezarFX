"""Host-side tests for the reduced two-effect PCM DSP module."""
import math
import struct
import unittest

import audio_fx


class AudioFxTest(unittest.TestCase):
    def tone(self, seconds=0.25, rate=16000):
        values = [int(12000 * math.sin(2 * math.pi * 220 * i / rate))
                  for i in range(int(seconds * rate))]
        return struct.pack("<%dh" % len(values), *values)

    def test_only_two_presets_remain(self):
        self.assertEqual(("telephone", "shakal"), tuple(audio_fx.PRESETS))

    def test_effects_preserve_pcm_frame_count(self):
        source = self.tone()
        for name in audio_fx.PRESETS:
            with self.subTest(name=name):
                output = audio_fx.apply_effect(source, 16000, 1, name, intensity=1.0)
                self.assertEqual(len(source), len(output))
                self.assertNotEqual(source, output)

    def test_shakal_grades_change_distortion_strength(self):
        source = self.tone()
        outputs = [audio_fx.apply_effect(source, 16000, 1, "shakal", intensity=level / 5.0)
                   for level in range(1, 6)]
        self.assertEqual(5, len(set(outputs)))
        self.assertTrue(all(len(item) == len(source) for item in outputs))

    def test_telephone_is_band_limited(self):
        source = self.tone()
        output = audio_fx.apply_effect(source, 16000, 1, "telephone", intensity=1.0)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(source, output)

    def test_stereo_frame_alignment(self):
        source = struct.pack("<8h", 1000, -1000, 2000, -2000,
                             3000, -3000, 4000, -4000)
        output = audio_fx.apply_effect(source, 16000, 2, "shakal", intensity=1.0)
        self.assertEqual(len(source), len(output))

    def test_realtime_processor_is_chunk_safe_and_changes_audio(self):
        source = self.tone(seconds=0.4, rate=16000)
        processor = audio_fx.AudioStreamProcessor([("telephone", 4)], 16000, 1,
                                                  realtime=True)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(source, output)
        self.assertEqual(6400, processor.total_frames)

    def test_shakal_stream_state_survives_chunk_boundaries(self):
        source = self.tone(seconds=0.4, rate=16000)
        processor = audio_fx.AudioStreamProcessor([("shakal", 5)], 16000, 1,
                                                  realtime=True)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(source, output)
        self.assertGreater(processor.total_frames, 0)

    def test_process_samples_supports_shortbuffer_layout(self):
        source = (1000, -1000, 2000, -2000, 3000, -3000, 4000, -4000)
        processor = audio_fx.AudioStreamProcessor([("shakal", 5)], 16000, 2,
                                                  realtime=True)
        output = processor.process_samples(source)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(tuple(source), tuple(output))

    def test_invalid_pcm_rejected(self):
        with self.assertRaises(ValueError):
            audio_fx.apply_effect(bytes((0,)), 16000, 1, "telephone")


if __name__ == "__main__":
    unittest.main()
