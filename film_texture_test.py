"""합성 영상으로 자동 현상의 미세 대비와 입자를 확인한다."""

import unittest
from unittest.mock import patch

import cv2
import numpy as np

import film_texture
from film_texture import grain_film, soften_film


def flat(color=.5, shape=(224, 336)):
    return np.full((*shape, 3), color, np.float32)


class FilmTextureTest(unittest.TestCase):
    def test_zero_is_exact(self):
        frame = np.random.default_rng(7).uniform(-.1, 1.2, (93, 117, 3)).astype(np.float32)
        before = frame.tobytes()
        self.assertIs(soften_film(frame, 0, 1), frame)
        self.assertIs(grain_film(frame, 0, 24, 1, 1), frame)
        self.assertEqual(before, frame.tobytes())

    def test_softness_preserves_color_and_edges(self):
        image = flat([.64, .5, .29])
        image += np.random.default_rng(10).normal(0, .025, (*image.shape[:2], 1)).astype(np.float32)
        original = image.copy()
        self.assertIs(soften_film(image, 14, 1), image)
        self.assertTrue(.78 < image[..., 1].std() / original[..., 1].std() < .95)
        np.testing.assert_allclose(np.diff(image, axis=2), np.diff(original, axis=2), atol=1e-6)
        edge = flat(.15)
        edge[:, :168] = .9
        result = soften_film(edge.copy(), 14, 1)
        self.assertLess(np.abs(result - edge).max() * 255, 1)
        self.assertTrue((np.diff(result[0, :, 0]) <= 1e-6).all())

    def test_grain_is_subtle_and_repeatable(self):
        base = flat()
        grain = grain_film(base.copy(), 12, 24, 1, 123)
        np.testing.assert_array_equal(grain, grain_film(base.copy(), 12, 24, 1, 123))
        self.assertFalse(np.array_equal(grain, grain_film(base.copy(), 12, 24, 1, 124)))
        self.assertFalse(np.ptp(grain, axis=2).any())
        self.assertLess(abs(grain.mean() - .5) * 255, .05)
        self.assertTrue(.8 < grain.std() * 255 < 1.7)
        for level in (0., .07, .93, 1.):
            self.assertLess(grain_film(flat(level), 12, 24, 1, 123).std(), grain.std() / 2)
        color = flat([.9, .5, .2])
        delta = grain_film(color.copy(), 12, 24, 1, 123) - color
        self.assertLess(delta[..., 0].std(), delta[..., 1].std())
        self.assertLess(np.ptp(delta, axis=2).mean() * 255, .3)

    def test_size_and_resolution(self):
        small = grain_film(flat(), 12, 24, 1, 89)
        large = grain_film(flat(), 12, 75, 1, 89)
        self.assertLess(np.diff(large, axis=1).std(), np.diff(small, axis=1).std() * .8)
        native = grain_film(flat(shape=(896, 1344)), 12, 24, 4, 89)
        reduced = cv2.resize(native, (336, 224), interpolation=cv2.INTER_AREA)
        self.assertGreater(np.corrcoef(small.ravel(), reduced.ravel())[0, 1], .97)

    def test_band_boundaries_and_cropped_view(self):
        base = np.random.default_rng(55).random((281, 357, 3), dtype=np.float32)
        original = base.copy()
        view = base[3:-4, 5:-7]
        expected = view.copy()
        for image, block in ((expected, 524288), (view, 15000)):
            with patch.object(film_texture, '_BLOCK', block):
                soften_film(image, 22, 3.5)
                grain_film(image, 14, 25, 3.5, 12)
        original[3:-4, 5:-7] = expected
        np.testing.assert_allclose(base, original, atol=1e-6)

    def test_tiny_images(self):
        for shape in ((1, 1), (1, 7), (9, 1), (48, 96)):
            image = flat(shape=shape)
            scale = max(shape) / 1700
            soften_film(image, 100, scale)
            grain_film(image, 100, 100, scale, 99)
            self.assertTrue(np.isfinite(image).all())
            self.assertEqual(image.dtype, np.float32)


if __name__ == '__main__':
    unittest.main()
