"""실제 사진이나 편집 기록을 열지 않는 필름 효과 회귀 테스트."""

import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from film_effects import apply_film_effects


def render(image, scale=1, **values):
    settings = SimpleNamespace(halation=0, halation_radius=25, halation_hue=25,
                               halation_threshold=85, bloom=0, bloom_radius=40,
                               highlight_rolloff=0)
    vars(settings).update(values)
    return apply_film_effects(image.copy(), settings, scale)


def lamp(color=1):
    image = np.full((128, 320, 3), .04, np.float32)
    image[16:112, 90:160] = color
    return image


class FilmEffectsTest(unittest.TestCase):
    def test_disabled_preserves_float_pixels(self):
        image = np.random.default_rng(0).uniform(-.1, 1.4, (51, 77, 3)).astype(np.float32)
        result = render(image, halation_radius=99, halation_threshold=0, bloom_radius=0)
        self.assertEqual(image.tobytes(), result.tobytes())

    def test_no_global_lift(self):
        image = lamp(.4)
        np.testing.assert_array_equal(render(image, halation=100, bloom=100, highlight_rolloff=100), image)
        uniform = np.full_like(image, .94)
        np.testing.assert_allclose(render(uniform, halation=100, bloom=100), uniform, atol=1e-6)

    def test_halation_appears_outside_the_light(self):
        image = lamp()
        red = render(image, halation=60, halation_hue=0)
        orange = render(image, halation=60, halation_hue=100)
        np.testing.assert_array_equal(red[64, 159], image[64, 159])
        np.testing.assert_array_equal(red[64, 250], image[64, 250])
        r, g, b = red[64, 160]
        self.assertTrue(r > g > b and r > .2)
        self.assertGreater(orange[64, 160, 1], g + .08)
        self.assertGreater(r, red[64, 165, 0])
        wide = render(image, halation=60, halation_radius=80)
        self.assertGreater(wide[64, 172, 0], red[64, 172, 0] + .04)

    def test_threshold_and_intensity(self):
        image = lamp(.75)
        np.testing.assert_array_equal(render(image, halation=60), image)
        low = render(image, halation=20, halation_threshold=55)
        high = render(image, halation=60, halation_threshold=55)
        self.assertTrue(high[64, 160, 0] > low[64, 160, 0] > image[64, 160, 0])

    def test_bloom_follows_source_color(self):
        neutral = render(lamp(), bloom=50)
        np.testing.assert_allclose(neutral[..., 0], neutral[..., 2], atol=1e-6)
        r, g, b = render(lamp((.5, .8, 1)), bloom=50)[64, 160]
        self.assertTrue(b > g > r > .04)
        tight = render(lamp(), bloom=50, bloom_radius=0)
        self.assertGreater(neutral[64, 175, 0], tight[64, 175, 0] + .02)

    def test_rolloff_preserves_hue_and_midtones(self):
        ramp = np.linspace(0, 1.5, 301, dtype=np.float32)[None, :, None]
        image = ramp * np.array([1, .7, .5], np.float32)
        result = render(image, highlight_rolloff=100)
        np.testing.assert_array_equal(result[:, :101], image[:, :101])
        self.assertTrue(np.all(np.diff(result[0, :, 0]) >= 0))
        np.testing.assert_allclose(result[..., 1], result[..., 0] * .7, atol=1e-6)
        self.assertTrue(.8 < result[0, 200, 0] < result[0, -1, 0] < 1)

    def test_native_scaling_and_band_boundaries(self):
        image = np.full((440, 451, 3), .05, np.float32)
        image[80:400, 100:350] = 1
        image[150:215, 70:104] = (.9, .9, .2)
        opts = dict(halation=68, bloom=20, highlight_rolloff=35)
        preview = render(image, **opts)
        full = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
        native = render(full, scale=3, **opts)
        reduced = cv2.resize(native, (451, 440), interpolation=cv2.INTER_AREA)
        np.testing.assert_allclose(reduced, preview, atol=1 / 255)
        odd = render(full[:-1, :-2], scale=3, **opts)
        np.testing.assert_allclose(odd, native[:-1, :-2], atol=1e-6)


if __name__ == '__main__':
    unittest.main()
