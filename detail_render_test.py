"""임시 합성 사진으로 편집창의 고해상도 현상과 한 장 캐시를 검증한다."""

from dataclasses import replace
from concurrent.futures import CancelledError
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

import engine
from detail_render import DetailRenderer
from sony_lens import SonyLens


class DetailRenderTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix='FilmLab-detail-')
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / '세부 확인.png'
        self.rgb = np.random.default_rng(17).integers(0, 256, (247, 396, 3), dtype=np.uint8)
        Image.fromarray(self.rgb).save(self.path)
        self.tone = np.linspace(0, 1, 2049, dtype=np.float32)**.85
        self.settings = replace(engine.FILM_STOCKS['CineStill 800T'], exposure=.2,
                                rotation=7, vertical=4, horizontal=-2,
                                crop_box=(.14, .12, .88, .97), crop_ratio='4:5')
        self.worker = DetailRenderer()

    def expected(self, settings, tone, edge=None):
        # 기존 1:1 처리 순서를 기준으로 비교한다.
        full = engine.prepare_edit_linear(self.path, settings)
        h, w = full.shape[:2]
        x, y, r, b = engine.crop_pixels((w, h), settings.crop_box,
                                        engine.CROP_RATIOS.get(settings.crop_ratio))
        crop = full[y:b, x:r]
        if edge:
            crop = engine.fast_preview(crop, edge)
        return engine.render(crop, settings, engine.seed_for(self.path), tone, aligned=True)

    def test_native_and_resized_match_existing_pipeline(self):
        original = self.path.read_bytes()
        lens = SonyLens((-230, -120, 430), (200, 125, 90), (-180, -115, -80), (0, 700, 1600))
        with patch.object(engine, 'parse_sony_lens', return_value=lens):
            for edge in (None, 89, 650):
                image = self.worker.render(self.path, self.settings, self.tone, edge=edge)
                self.assertIsInstance(image, Image.Image)
                np.testing.assert_array_equal(image, self.expected(self.settings, self.tone, edge))
                if edge:
                    self.assertLessEqual(max(image.size), min(edge, 247))
            with self.assertRaises(ValueError):
                self.worker.render(self.path, self.settings, self.tone, edge=0)
        self.assertEqual(self.path.read_bytes(), original)

    def test_before_and_profile_switch(self):
        with patch.object(engine, 'parse_sony_lens', return_value=object()), \
                patch.object(engine, 'sony_lens_correct') as lens:
            for profile in ('Standard', 'Neutral'):
                edits = replace(self.settings, profile=profile)
                baseline = engine.Settings(profile=profile, lens_auto=False,
                                           crop_box=edits.crop_box, crop_ratio=edits.crop_ratio)
                image = self.worker.render(self.path, edits, self.tone, edge=103, before=True)
                expected = self.expected(baseline, self.tone if profile == 'Standard' else None, 103)
                np.testing.assert_array_equal(image, expected)
            lens.assert_not_called()

    def test_one_source_per_worker(self):
        second = self.path.with_name('두 번째.png')
        second.write_bytes(self.path.read_bytes())
        settings = engine.Settings()
        with patch.object(engine, 'load_linear', wraps=engine.load_linear) as decode:
            self.worker.render(self.path, settings, None, edge=64)
            self.worker.render(self.path, self.settings, self.tone)
            self.worker.render(self.path, settings, None, before=True)
            self.assertEqual(decode.call_count, 1)
            # 합성 파일의 수정 시간과 크기를 각각 독립적으로 바꾼다.
            stamp = self.path.stat().st_mtime_ns + 2_000_000_000
            os.utime(self.path, ns=(stamp, stamp))
            self.worker.render(self.path, settings, None)
            self.assertEqual(decode.call_count, 2)
            with self.path.open('ab') as data:
                data.write(b'padding')
            os.utime(self.path, ns=(stamp, stamp))
            self.worker.render(self.path, settings, None)
            self.assertEqual(decode.call_count, 3)
            self.worker.render(second, settings, None)
            self.worker.render(self.path, settings, None)
            self.assertEqual(decode.call_count, 5)
            self.worker.clear()
            self.worker.render(self.path, settings, None)
            self.assertEqual(decode.call_count, 6)

    def test_obsolete_job_does_not_render(self):
        cancel = Event()
        cancel.set()
        with patch.object(engine, 'render') as render:
            with self.assertRaises(CancelledError):
                self.worker.render(self.path, self.settings, self.tone, cancel=cancel)
            render.assert_not_called()

    def test_raw_pixel_limit_and_cached_decode(self):
        path = self.path.with_suffix('.ARW')
        path.touch()
        raw = MagicMock()
        raw.__enter__.return_value = raw
        raw.sizes = SimpleNamespace(width=8000, height=5626, flip=0)
        raw.postprocess.return_value = self.rgb.astype(np.uint16) * 257
        with patch.object(engine.rawpy, 'imread', return_value=raw):
            with self.assertRaisesRegex(ValueError, '4,500만'):
                self.worker.render(path, self.settings, self.tone)
            self.assertFalse(self.worker.native_allowed)
            raw.postprocess.assert_not_called()
            for edge in (65, 106):
                image = self.worker.render(path, self.settings, self.tone, edge=edge)
                self.assertEqual(max(image.size), edge)
            self.assertEqual(raw.postprocess.call_count, 1)
            self.assertTrue(raw.postprocess.call_args.kwargs['half_size'])
            with self.assertRaisesRegex(ValueError, '4,500만'):
                self.worker.render(path, self.settings, self.tone)
            self.worker.clear()
            raw.sizes.height = 5625
            self.worker.render(path, self.settings, self.tone, edge=65)
            self.assertTrue(self.worker.native_allowed)
            self.worker.render(path, self.settings, self.tone)
            self.assertEqual(raw.postprocess.call_count, 2)
            self.assertFalse(raw.postprocess.call_args.kwargs['half_size'])


if __name__ == '__main__':
    unittest.main()
