"""합성 장면만으로 참고 사진의 색감 변환을 검증한다."""

import json
import unittest

import numpy as np

from color_match import apply_match, build_match, validate_match


def ramp():
    return np.tile(np.arange(256, dtype=np.uint8)[None, :, None], (53, 1, 3))


def tint(image, offset):
    return np.clip(image.astype(float) + offset, 0, 255).astype(np.uint8)


def colorful():
    return np.random.default_rng(17).integers(0, 256, (109, 161, 3), dtype=np.uint8)


class ColorMatchTest(unittest.TestCase):
    def test_warm_and_cool_on_different_frames(self):
        source = ramp()
        reference = source[::2, ::-1].transpose(1, 0, 2)
        warm = build_match(source, tint(reference, [24, 3, -24]))
        cool = build_match(source, tint(reference, [-24, 0, 28]))
        for model, sign in ((warm, 1), (cool, -1)):
            result = apply_match(source, model, 100).astype(int)
            self.assertGreater(sign * (result[0, 128, 0] - result[0, 128, 2]), 28)
            # 8비트 중성 계조의 순서와 연속성 유지.
            steps = np.diff(result[0].mean(axis=1))
            self.assertTrue(steps.min() >= 0 and steps.max() <= 2)
            np.testing.assert_array_equal(result[0, [0, -1]], source[0, [0, -1]])

    def test_split_tone_and_skin_protection(self):
        source = ramp()
        offsets = np.where(source[..., :1] < 128, [-20, 0, 26], [24, 0, -22])
        model = build_match(source, tint(source, offsets))
        out = apply_match(source, model, 100).astype(int)
        self.assertGreater(out[0, 64, 2] - out[0, 64, 0], 20)
        self.assertGreater(out[0, 192, 0] - out[0, 192, 2], 20)
        patch = np.uint8([[[210, 150, 114], [160, 160, 160]]])
        warm = build_match(source, tint(source, [24, 3, -24]))
        delta = np.abs(apply_match(patch, warm, 100).astype(int) - patch)
        self.assertLess(delta[0, 0].max(), delta[0, 1].max() * .7)

    def test_tone_and_saturation(self):
        source = ramp()
        contrast = build_match(source, tint(source, (source.astype(float) - 128) * .4))
        out = apply_match(source, contrast, 100)
        self.assertLess(out[0, 64, 0], 60)
        self.assertGreater(out[0, 192, 0], 195)
        bright = apply_match(source, build_match(source, tint(source, 100)), 100)
        self.assertLessEqual(np.max(bright.astype(int) - source), 18)
        source = colorful()
        muted = (source * .2 + source.mean(2, keepdims=True) * .8).astype(np.uint8)
        out = apply_match(source, build_match(source, muted), 100)
        self.assertLess(np.ptp(out, axis=2).mean(), np.ptp(source, axis=2).mean() * .65)
        self.assertGreater(np.ptp(out, axis=2).mean(), 15)
        gray = apply_match(source, build_match(source, ramp()), 100)
        self.assertFalse(np.ptp(gray, axis=2).any())
        self.assertGreater(gray.std(), 25)
        close = np.uint8([[[205, 100, 32], [22, 136, 50]]])
        gray = apply_match(close, build_match(close, ramp()), 100)
        self.assertFalse(np.ptp(gray, axis=2).any())

    def test_strength_save_and_replay(self):
        source, ref = colorful(), tint(ramp(), [-19, 3, 23])
        model = build_match(source, ref)
        encoded = json.dumps(model, allow_nan=False)
        self.assertLess(len(encoded), 2048)
        restored = json.loads(encoded)
        self.assertTrue(validate_match(restored))
        full = apply_match(source, model, 100)
        half = apply_match(source, restored, 50)
        np.testing.assert_allclose(half, .5 * source + .5 * full, atol=1)
        np.testing.assert_array_equal(apply_match(source, model, 0), source)
        np.testing.assert_array_equal(apply_match(source[::3, ::2], restored, 100), full[::3, ::2])
        np.testing.assert_array_equal(source, colorful())
        np.testing.assert_array_equal(ref, tint(ramp(), [-19, 3, 23]))

    def test_same_and_poor_color_distribution(self):
        for source in (colorful(), ramp(), np.zeros((1, 1, 3), np.uint8)):
            same = build_match(source, source.copy())
            np.testing.assert_array_equal(apply_match(source, same, 100), source)
        for color in ([0, 0, 0], [255, 255, 255], [0, 0, 255], [255, 0, 0]):
            reference = np.full((9, 31, 3), color, np.uint8)
            model = build_match(ramp(), reference)
            self.assertTrue(validate_match(model))
            np.testing.assert_allclose(apply_match(ramp(), model, 100), ramp(), atol=3)

    def test_invalid_data(self):
        model = build_match(ramp(), colorful())
        for value in (None, {}, {**model, 'version': True}, {**model, 'mono': np.inf},
                      {**model, 'a': [float('nan')] * 9}, {**model, 'b': []},
                      {**model, 'sat': [6] * 9}, {**model, 'path': 'x'}):
            self.assertFalse(validate_match(value))
            with self.assertRaises(ValueError):
                apply_match(ramp(), value, 50)
        for source in (ramp()[:0], ramp()[..., 0], ramp().astype(float)):
            with self.assertRaises(ValueError):
                build_match(source, ramp())


if __name__ == '__main__':
    unittest.main()
