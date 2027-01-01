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

    def test_stream_processor_voice_chain(self):
        source = self.tone(seconds=0.3, rate=16000)
        processor = audio_fx.AudioStreamProcessor(
            [("voice_feminine", 1), ("radio", 1)], 16000, 1)
        chunks = [source[i:i + 1024] for i in range(0, len(source), 1024)]
        output = b"".join(processor.process_pcm(chunk) for chunk in chunks)
        self.assertEqual(len(source), len(output))

    def test_invalid_pcm_rejected(self):
        with self.assertRaises(ValueError):
            audio_fx.apply_effect(b"\x00", 16000, 1, "telephone")


if __name__ == "__main__":
    unittest.main()
