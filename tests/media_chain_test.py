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

    def test_audio_two_steps_round_trip(self):
        chain = (("voice_feminine", 3), ("radio", 12))
        code = media_chain.encode_audio_chain(chain)
        self.assertLess(code, 2 ** 24)
        self.assertEqual(chain, media_chain.decode_audio_chain(code))

    def test_empty_and_unknown_codes(self):
        self.assertEqual((), media_chain.decode_video_chain(1.5707963))
        self.assertEqual((), media_chain.decode_audio_chain(0.35))
        self.assertEqual(0.35, media_chain.encode_audio_chain(()))

    def test_chain_limits_are_enforced(self):
        with self.assertRaises(ValueError):
            media_chain.encode_video_chain([
                (media_chain.VIDEO_EFFECT_IDS[0], 1),
                (media_chain.VIDEO_EFFECT_IDS[1], 1),
                (media_chain.VIDEO_EFFECT_IDS[2], 1),
            ])
        with self.assertRaises(ValueError):
            media_chain.encode_audio_chain([
                ("telephone", 1), ("radio", 1), ("echo", 1),
            ])


if __name__ == "__main__":
    unittest.main()
