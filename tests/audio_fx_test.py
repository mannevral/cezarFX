"""Host-side tests for Shakal PCM DSP."""
import math
import struct
import unittest

import audio_fx


class AudioFxTest(unittest.TestCase):
    def tone(self, frequency=220, seconds=0.25, rate=16000, amplitude=12000):
        values = [int(amplitude * math.sin(2 * math.pi * frequency * i / rate))
                  for i in range(int(seconds * rate))]
        return struct.pack("<%dh" % len(values), *values)

    def test_only_shakal_remains(self):
        self.assertEqual(("shakal",), tuple(audio_fx.PRESETS))

    def test_shakal_preserves_pcm_frame_count_and_changes_audio(self):
        source = self.tone()
        output = audio_fx.apply_effect(source, 16000, 1, "shakal", intensity=1.0)
        self.assertEqual(len(source), len(output))
        self.assertNotEqual(source, output)

    def test_shakal_grades_change_distortion_strength(self):
        source = self.tone()
        outputs = [audio_fx.apply_effect(source, 16000, 1, "shakal", intensity=level / 5.0)
                   for level in range(1, 6)]
        self.assertEqual(5, len(set(outputs)))
        self.assertTrue(all(len(item) == len(source) for item in outputs))

    def test_shakal_adds_heavy_low_frequency_overload(self):
        source = self.tone(frequency=75, seconds=0.5, amplitude=3500)
        output = audio_fx.apply_effect(source, 16000, 1, "shakal", intensity=1.0)
        samples = struct.unpack("<%dh" % (len(output) // 2), output)
        self.assertGreater(max(abs(x) for x in samples), 10000)

    def test_stereo_frame_alignment(self):
        source = struct.pack("<8h", 1000, -1000, 2000, -2000,
                             3000, -3000, 4000, -4000)
        output = audio_fx.apply_effect(source, 16000, 2, "shakal", intensity=1.0)
        self.assertEqual(len(source), len(output))

    def test_realtime_processor_is_chunk_safe_and_changes_audio(self):
        source = self.tone(seconds=0.4, rate=16000)
        processor = audio_fx.AudioStreamProcessor([("shakal", 4)], 16000, 1,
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
            audio_fx.apply_effect(bytes((0,)), 16000, 1, "shakal")


if __name__ == "__main__":
    unittest.main()
