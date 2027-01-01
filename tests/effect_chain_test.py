"""Tests for ordered effect-chain normalization and application."""
import unittest

import effect_chain


class FakeBackend:
    def __init__(self):
        self.released = []

    def release(self, image):
        self.released.append(image)


class FakeEngine:
    def run(self, effect_id, backend, source):
        return (source, effect_id)


class FailingEngine:
    def run(self, effect_id, backend, source):
        if effect_id == "fail":
            raise RuntimeError("render failed")
        return (source, effect_id)


class EffectChainTest(unittest.TestCase):
    def test_normalize_clamps_repeat(self):
        chain = effect_chain.normalize_chain([("a", 0), ("b", 99)])
        self.assertEqual([(x.effect_id, x.repeat) for x in chain], [("a", 1), ("b", 12)])

    def test_round_trip(self):
        chain = [("a", 3), ("b", 1), ("c", 2)]
        self.assertEqual(effect_chain.decode_chain(effect_chain.encode_chain(chain)),
                         effect_chain.normalize_chain(chain))

    def test_photo_chain_preserves_order_and_releases_intermediates(self):
        backend = FakeBackend()
        result = effect_chain.apply_photo_chain(
            FakeEngine(), backend, "source", [("a", 2), ("b", 1)])
        self.assertEqual(result, ((("source", "a"), "a"), "b"))
        self.assertEqual(len(backend.released), 2)

    def test_failed_chain_releases_only_live_intermediate(self):
        backend = FakeBackend()
        with self.assertRaises(RuntimeError):
            effect_chain.apply_photo_chain(
                FailingEngine(), backend, "source", [("a", 1), ("fail", 1)])
        self.assertEqual(backend.released, [("source", "a")])

    def test_invalid_step_rejected(self):
        with self.assertRaises(ValueError):
            effect_chain.normalize_chain([("", 1)])


if __name__ == "__main__":
    unittest.main()
