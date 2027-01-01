"""Pure tests for the serialized effect-chain codecs."""
import unittest

import media_chain


class MediaChainTest(unittest.TestCase):
    def test_video_single_uses_legacy_code(self):
        effect = media_chain.VIDEO_EFFECT_IDS[0]
        code = media_chain.encode_video_chain([(effect, 1)])
        self.assertEqual(((effect, 1),), media_chain.decode_video_chain(code))

    def test_video_two_steps_and_repeat_round_trip(self):
        chain = (
            (media_chain.VIDEO_EFFECT_IDS[3], 12),
            (media_chain.VIDEO_EFFECT_IDS[-1], 7),
        )
        code = media_chain.encode_video_chain(chain)
        self.assertLess(code, 2 ** 24)
        self.assertEqual(chain, media_chain.decode_video_chain(float(code)))

    def test_video_four_steps_round_trip(self):
        chain = (
            (media_chain.VIDEO_EFFECT_IDS[0], 2),
            (media_chain.VIDEO_EFFECT_IDS[8], 4),
            (media_chain.VIDEO_EFFECT_IDS[20], 12),
            (media_chain.VIDEO_EFFECT_IDS[-1], 3),
        )
        first, second = media_chain.encode_video_chain_parts(chain)
        self.assertLess(first, 2 ** 24)
        self.assertLess(second, 2 ** 24)
        self.assertEqual(chain, media_chain.decode_video_chain_parts(float(first), float(second)))

    def test_audio_intensity_round_trip(self):
        for effect in ("telephone", "shakal"):
            for level in range(1, 6):
                chain = ((effect, level),)
                encoded = media_chain.encode_audio_chain(chain)
                self.assertEqual(3, len(encoded))
                self.assertTrue(all(0 <= value < 2 ** 24 for value in encoded))
                point = type("Point", (), {"x": encoded[1], "y": encoded[2]})()
                self.assertEqual(chain, media_chain.decode_audio_chain(encoded[0], point))

    def test_audio_legacy_decode_uses_original_effect_ids(self):
        legacy = media_chain.LEGACY_AUDIO_EFFECT_IDS
        old = 1000000 + ((legacy.index("voice_feminine") + 1) << 13
                         | (2 << 9) | ((legacy.index("radio") + 1) << 4) | 11)
        self.assertEqual((("voice_feminine", 3), ("radio", 5)),
                         media_chain.decode_audio_chain(old))

    def test_empty_and_unknown_codes(self):
        self.assertEqual((), media_chain.decode_video_chain(1.5707963))
        self.assertEqual((), media_chain.decode_audio_chain(0.35))
        self.assertEqual((0.35, 0.5, 0.5), media_chain.encode_audio_chain(()))

    def test_audio_chain_limit_is_one(self):
        with self.assertRaises(ValueError):
            media_chain.encode_audio_chain([("telephone", 1), ("shakal", 5)])


if __name__ == "__main__":
    unittest.main()
