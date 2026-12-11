from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import unittest

from PIL import Image

from crop_tools import crop_pixels
from engine import ExportOptions, Settings, export_geometry, export_one


class ExportTests(unittest.TestCase):
    def test_resize_and_crop(self):
        self.assertEqual(export_geometry((1500, 1000), ExportOptions(resize='Exact', width=480, height=600)),
                         ((350, 0, 1150, 1000), (480, 600)))
        self.assertEqual(export_geometry((1500, 1000), ExportOptions(resize='Fit', width=1000, height=500))[1],
                         (750, 500))
        self.assertEqual(crop_pixels((800, 600), (.25, .25, .75, .75), (4, 5)), (280, 150, 520, 450))

    def test_rejects_oversized_exact_export(self):
        for option in (ExportOptions(resize='Exact', width=1100, height=1100),
                       ExportOptions(resize='Exact', width=10000, height=10000, upscale=True)):
            with self.assertRaises(ValueError):
                export_geometry((800, 600), option)

    def test_jpg_and_webp_without_changing_source(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            source = folder / 'input.png'
            Image.new('RGB', (300, 200), '#7789ac').save(source)
            original = hashlib.sha256(source.read_bytes()).digest()
            for mode, ext, format in [('Original', 'jpg', 'JPEG'), ('DCWebP', 'webp', 'WEBP')]:
                output = folder / f'output.{ext}'
                opts = ExportOptions(mode=mode, quality=82, resize='Width', width=120)
                export_one(source, output, Settings(), opts)
                with Image.open(output) as image:
                    self.assertEqual(image.size, (120, 80))
                    self.assertEqual(image.format, format)
                    self.assertTrue(image.info.get('icc_profile'))
                with self.assertRaises(FileExistsError):
                    export_one(source, output, Settings(), opts)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original)


if __name__ == '__main__':
    unittest.main()
