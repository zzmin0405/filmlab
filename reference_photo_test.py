"""합성 이미지 및 가상 클립보드로 참고 사진 로더를 검사한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageCms

import reference_photo as ref


def must_fail(fn, fragment):
    try:
        fn()
    except ref.ReferencePhotoError as err:
        assert fragment in str(err), err
        return
    raise AssertionError(fragment)


def check_files(folder):
    test = Image.new('RGB', (240, 150), (130, 180, 90))
    for ext in ('jpg', 'png', 'webp', 'tif', 'bmp'):
        path = folder / f'시험.{ext}'
        test.save(path)
        before = path.read_bytes()
        result = ref.read_reference(path, 80)
        assert result.shape == (50, 80, 3) and result.dtype == np.uint8
        np.testing.assert_allclose(result[20, 40], [130, 180, 90], atol=4)
        assert path.read_bytes() == before

    exif = Image.Exif()
    exif[274] = 6
    test.save(folder/'rotated.jpg', exif=exif)
    assert ref.read_reference(folder/'rotated.jpg').shape == (240, 150, 3)
    lab = ImageCms.createProfile('LAB')
    colored = ImageCms.profileToProfile(test, ImageCms.createProfile('sRGB'), lab, outputMode='LAB')
    colored.save(folder/'lab.tif')
    np.testing.assert_allclose(ref.read_reference(folder/'lab.tif')[0, 0], [130, 180, 90], atol=4)

    path = folder/'broken.jpg'
    path.write_bytes(b'unknown')
    must_fail(lambda: ref.read_reference(path), '형식')
    must_fail(lambda: ref.read_reference(folder/'missing.png'), '찾지')
    with patch.object(ref, 'MAX_PIXELS', 2000):
        must_fail(lambda: ref.read_reference(folder/'rotated.jpg'), '화소')
    must_fail(lambda: ref.read_reference(Image.new('RGB', (0, 0))), '비어')
    must_fail(lambda: ref.read_reference(Image.new('RGBA', (10, 9))), '투명')
    cutout = Image.new('RGBA', (120, 80), (1, 7, 9, 0))
    cutout.paste((90, 50, 110, 255), (10, 15, 110, 65))
    cutout.paste((1, 7, 8, 0), (20, 25, 70, 50))
    before = cutout.tobytes()
    pixels = ref.read_reference(cutout)
    assert pixels.shape == (50, 100, 3)
    assert (pixels == (90, 50, 110)).all() and cutout.tobytes() == before
    gray = Image.new('LA', (14, 20), (88, 255)).convert('La')
    assert (ref.read_reference(gray) == 88).all()
    gray16 = Image.fromarray(np.full((8, 10), 32768, np.uint16))
    assert (ref.read_reference(gray16) == 128).all()


def check_clipboard(folder):
    with patch.object(ref.ImageGrab, 'grabclipboard') as grab:
        file = folder/'시험.png'
        grab.return_value = [str(file)]
        assert ref.read_clipboard() == file
        grab.return_value = [str(file), str(file)]
        must_fail(ref.read_clipboard, '한 장')
        for item in (None, 'https://example.invalid/test', []):
            grab.return_value = item
            must_fail(ref.read_clipboard, '사진 자체')
        grab.return_value = [r'\\server\share\test.png']
        must_fail(ref.read_clipboard, 'PC')
        photo = Image.new('RGBA', (20, 32), (12, 34, 56, 255))
        grab.return_value = photo
        clone = ref.read_clipboard()
        photo.close()
        assert (ref.read_reference(clone) == (12, 34, 56)).all()
        grab.side_effect = OSError('busy')
        must_fail(ref.read_clipboard, '다시 복사')


def check_raw(folder):
    path = folder / 'mock.ARW'
    linear = np.full((80, 120, 3), .2, np.float32)
    lut = ref.engine.standard_lut(linear)
    with patch.object(ref.engine, 'source_dimensions', return_value=(120, 80)), \
         patch.object(ref.engine, 'load_linear', return_value=linear) as load, \
         patch.object(ref.engine, 'reference_lut', return_value=lut) as tone:
        output = ref.read_reference(path, 60)
        load.assert_called_once_with(path, edge=1700)
        tone.assert_called_once_with(path, linear)
        expected = ref.engine.render(linear, ref.engine.Settings(), tone=lut)
        np.testing.assert_array_equal(output, ref.engine.fast_preview(expected, edge=60))


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-reference-') as directory:
        folder = Path(directory)
        check_files(folder)
        check_clipboard(folder)
        check_raw(folder)
    print('통과 · 로컬 참고 사진, ICC와 EXIF, 투명 여백, 잘못된 입력, 가상 클립보드와 RAW')
