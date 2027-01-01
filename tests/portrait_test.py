"""Host-side tests for the Portrait Lite effect path."""
import unittest

import effects
import shaders


class FakeBackend:
    def __init__(self):
        self.released = []
        self.calls = []

    def size(self, image):
        return image[1], image[2]

    def resize(self, image, width, height, smooth):
        return ("resize", width, height)

    def shade(self, fragment, images, uniforms, width, height):
        self.calls.append((fragment, tuple(uniforms.items()), width, height))
        return ("shade", width, height)

    def release(self, image):
        self.released.append(image)


class PortraitTest(unittest.TestCase):
    def test_portrait_uses_blurred_background_and_continuous_strength(self):
        backend = FakeBackend()
        source = ("source", 1200, 1600)
        output = effects.run("portrait:0.65", backend, source)
        self.assertEqual(("shade", 1200, 1600), output)
        portrait_call = next(call for call in backend.calls if call[0] == shaders.PORTRAIT)
        uniforms = dict(portrait_call[1])
        self.assertEqual((0.50, 0.43, 0.235, 0.345), uniforms["uFocus"])
        self.assertEqual((0.22, 0.65), uniforms["uFeather"])

    def test_portrait_strength_is_clamped(self):
        backend = FakeBackend()
        effects.run("portrait:1.75", backend, ("source", 640, 480))
        portrait_call = next(call for call in backend.calls if call[0] == shaders.PORTRAIT)
        self.assertEqual((0.22, 1.0), dict(portrait_call[1])["uFeather"])

    def test_invalid_portrait_strength_is_rejected(self):
        with self.assertRaises(ValueError):
            effects.run("portrait:strong", FakeBackend(), ("source", 10, 10))


if __name__ == "__main__":
    unittest.main()
