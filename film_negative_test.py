"""자동 필름 현상의 색·계조·구도별 측광을 합성 사진으로 검사한다."""

from dataclasses import replace
import unittest

import numpy as np

import engine
from film_negative import meter_scene


def gray(value, h=80, w=120):
    return np.full((h, w, 3), value, dtype=np.float32)


class NegativeTest(unittest.TestCase):
    def test_exposure_keeps_highlight_order(self):
        ramp = np.broadcast_to(np.linspace(0, 1, 1024, dtype=np.float32)[None, :, None],
                               (16, 1024, 3)).copy()
        tone = engine.standard_lut(ramp)
        for name, preset in engine.NEGATIVE_LOOKS.items():
            with self.subTest(name=name):
                s = replace(preset, exposure=.75, grain=0, softness=0)
                row = engine.render(ramp, s, tone=tone)[8]
                self.assertTrue((np.diff(row.mean(axis=1)) >= 0).all())
                self.assertGreaterEqual(len(np.unique(row[-102:], axis=0)), 5)
                self.assertLess(row.max(), 255)
                self.assertLess(row[0].max(), 10)

    def test_meter_limits_and_backlight(self):
        night = gray(.004)
        night[8:12, 20:30] = 1
        self.assertLessEqual(meter_scene(night).ev, .2)
        backlit = gray(.018)
        backlit[:, -30:] = .97
        self.assertGreater(meter_scene(backlit).fill, meter_scene(gray(.018)).fill)
        portrait = next(s for s in engine.NEGATIVE_LOOKS.values() if s.look == 'NegPortra400')
        foreground = engine.render(backlit, portrait)[:, :60].mean()
        plain = engine.render(gray(.018), portrait)[:, :60].mean()
        self.assertGreater(foreground, plain + 1)
        self.assertLess(meter_scene(backlit).glow, meter_scene(night).glow)
        self.assertLess(meter_scene(gray(.73)).ev, 0)
        self.assertTrue(0 < meter_scene(gray(.07)).ev <= .5)
        overbright = np.ones(2049, dtype=np.float32)
        self.assertLessEqual(meter_scene(gray(.07), overbright).ev, .5)

    def test_color_direction_and_manual_exposure(self):
        frame = gray(.18)
        colors = {}
        for preset in engine.NEGATIVE_LOOKS.values():
            s = replace(preset, grain=0)
            rgb = engine.render(frame, s)[40, 60].astype(int)
            colors[s.look] = rgb
            self.assertGreater(engine.render(frame, replace(s, exposure=1)).mean(), rgb.mean() + 25)
        gold, portra = colors['NegGold200'], colors['NegPortra400']
        superia, night = colors['NegSuperia400'], colors['Neg800T']
        self.assertGreater(gold[0] - gold[2], portra[0] - portra[2])
        self.assertGreater(portra[0], portra[2])
        self.assertGreater(superia[1], superia[0])
        self.assertGreater(night[2], night[0] + 10)

    def test_frame_excludes_outside_lights(self):
        # 구도 밖의 밝은 픽셀이 측광, 광원 확산, 입자 좌표에 영향을 주면 안 된다.
        frame = gray(1, 320, 480)
        scene = np.random.default_rng(24).uniform(.003, .18, (160, 240, 3)).astype(np.float32)
        scene[5:14, 14:24] = 1
        frame[80:240, 120:360] = scene
        original = frame.copy()
        for preset in engine.NEGATIVE_LOOKS.values():
            s = replace(preset, crop_box=(.25, .25, .75, .75))
            full = engine.render(frame, s, seed=46)
            cropped = engine.render(scene, s, seed=46, aligned=True)
            np.testing.assert_array_equal(full[80:240, 120:360], cropped)
        np.testing.assert_array_equal(frame, original)

    def test_night_light_has_red_edge_only_near_lamp(self):
        frame = gray(.007, 480, 720)
        frame[205:275, 325:395] = 1
        preset = next(s for s in engine.NEGATIVE_LOOKS.values() if s.look == 'Neg800T')
        s = replace(preset, grain=0)
        delta = engine.render(frame, s).astype(int) - engine.render(frame, replace(s, halation=0))
        self.assertGreater(delta[240, 324, 0], 10)
        self.assertGreater(delta[240, 324, 0], 3 * delta[240, 324, 1])
        np.testing.assert_array_equal(delta[240, 360], 0)
        np.testing.assert_array_equal(delta[240, 100], 0)


if __name__ == '__main__':
    unittest.main()
