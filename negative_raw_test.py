"""RGGB 베이어 패턴으로 합성한 DNG의 필름 현상과 원본 크기 내보내기를 검사한다."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rawpy
from PIL import Image, TiffImagePlugin


WIDTH, HEIGHT = 1536, 1024
BLACK, WHITE = 256, 16383
GRAYS = (.001, .004, .012, .025, .05, .09, .13, .18, .24, .32, .42, .53, .62, .73, .85, .98)
COLORS = ((.65, .07, .04), (.07, .38, .05), (.05, .12, .58), (.51, .29, .16),
          (.66, .46, .07), (.07, .44, .47), (.53, .09, .37), (.67, .41, .29))


def make_raw(path):
    """임시 폴더의 새 경로에 비압축 RGGB DNG 한 장을 만든다."""
    path = Path(path)
    h, w = HEIGHT//2, WIDTH//2
    band = h//4
    chart = np.full((h, w, 3), .003, np.float32)
    chart[:band] = np.repeat(GRAYS, w//len(GRAYS))[:, None]
    chart[band:2*band] = np.repeat(COLORS, w//len(COLORS), axis=0)
    chart[2*band:3*band] = np.linspace(0, 1, w)[:, None]
    y, x = np.ogrid[:h, :w]
    for cx, radius, rgb in ((160, 13, (1, 1, 1)), (370, 6, (1, .72, .43)), (615, 21, (.61, .81, 1))):
        chart[(x-cx)**2 + (y-448)**2 <= radius**2] = rgb

    codes = np.rint(BLACK + chart * (WHITE-BLACK)).astype(np.uint16)
    sensor = np.empty((HEIGHT, WIDTH), np.uint16)
    sensor[0::2, 0::2] = codes[:, :, 0]
    sensor[0::2, 1::2] = sensor[1::2, 0::2] = codes[:, :, 1]
    sensor[1::2, 1::2] = codes[:, :, 2]

    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[254], tags[262], tags[277] = 0, 32803, 1  # 원본, CFA, 픽셀당 표본 1개
    tags[271], tags[272], tags[274] = 'FilmLab', 'Synthetic', 1
    tags[33421], tags[33422] = (2, 2), bytes((0, 1, 1, 2))
    tags[50706], tags[50707] = bytes((1, 4, 0, 0)), bytes((1, 1, 0, 0))
    tags[50708], tags[50710], tags[50711] = 'FilmLab Synthetic', bytes((0, 1, 2)), 1
    tags[50714], tags[50717] = BLACK, WHITE
    # D65 표준광에서 XYZ를 선형 sRGB 센서 응답으로 바꾸는 행렬.
    matrix = (32405, -15371, -4985, -9693, 18760, 415, 556, -2040, 10572)
    tags[50721] = tuple(TiffImagePlugin.IFDRational(x, 10000) for x in matrix)
    tags[50728], tags[50778] = (TiffImagePlugin.IFDRational(1),)*3, 21
    tags.tagtype.update({33421: 3, 33422: 1, 50706: 1, 50707: 1, 50708: 2, 50710: 1,
                         50711: 3, 50714: 3, 50717: 4, 50721: 10, 50728: 5, 50778: 3})
    with path.open('xb') as output:
        Image.fromarray(sensor).save(output, format='TIFF', tiffinfo=tags)
    return path


def samples(pixels):
    """흑백과 색상 칸의 중앙 절반만 평균 내서 입자와 경계 보간 영향을 줄인다."""
    h, w = pixels.shape[:2]
    result = []
    for row, count in enumerate((len(GRAYS), len(COLORS))):
        dy, dx = h//4, w//count
        y = row*dy + dy//4
        for i in range(count):
            x = i*dx + dx//4
            result.append(pixels[y:y+dy//2, x:x+dx//2].mean(axis=(0, 1), dtype=np.float64))
    return np.asarray(result)


def highlights(patches):
    # 노출을 +0.75 EV 올리면 0.62 이상의 네 칸이 모두 선형 RGB 1.0을 넘는다.
    return patches[len(GRAYS)-4:len(GRAYS)] @ np.array([.2126, .7152, .0722])


def check_sensor(path):
    import engine
    with rawpy.imread(str(path)) as raw:
        assert raw.raw_image_visible.shape == (HEIGHT, WIDTH)
        assert bytes(raw.color_desc[i] for i in raw.raw_pattern.ravel()) == b'RGGB'
        assert raw.black_level_per_channel[0] == BLACK and raw.white_level == WHITE
    preview = engine.load_linear(path, edge=1700)
    full = engine.load_linear(path)
    assert preview.shape == (HEIGHT//2, WIDTH//2, 3)
    assert full.shape == (HEIGHT, WIDTH, 3)
    expected = np.vstack((np.repeat(np.asarray(GRAYS)[:, None], 3, axis=1), COLORS))
    for pixels in (preview, full):
        np.testing.assert_allclose(samples(pixels), expected, atol=.002)
    return preview, full


def run(folder):
    import engine
    src = make_raw(folder/'합성 센서.dng')
    digest = sha256(src.read_bytes()).digest()
    preview, full = check_sensor(src)
    seed = engine.seed_for(src)
    lut = engine.reference_lut(src, preview)
    assert len(engine.NEGATIVE_LOOKS) == 4
    signatures = set()
    for index, (name, preset) in enumerate(engine.NEGATIVE_LOOKS.items()):
        settings = replace(preset, exposure=.75)
        tone = lut if settings.profile == 'Standard' else None
        quick = samples(engine.render(preview, settings, seed, tone))
        native = samples(engine.render(full, settings, seed, tone))
        np.testing.assert_allclose(quick, native, atol=3, err_msg=name)
        signatures.add(native.round().astype(np.uint8).tobytes())

        target = folder / f'필름-{index}.jpg'
        engine.export_one(src, target, settings)
        with Image.open(target) as image:
            assert image.format == 'JPEG' and image.size == (WIDTH, HEIGHT)
            assert image.info['icc_profile'] == engine.SRGB
            saved = samples(np.asarray(image))
        np.testing.assert_allclose(saved, native, atol=3, err_msg=name)
        for patches in (quick, native, saved):
            values = highlights(patches)
            assert np.all(np.diff(values) > .25) and np.ptp(values) > 3, (name, values)
        print(name, '· +0.75 EV, JPEG 밝은 네 단계', highlights(saved).round(2))
    assert len(signatures) == len(engine.NEGATIVE_LOOKS)
    assert sha256(src.read_bytes()).digest() == digest
    print('통과 · 합성 DNG, 필름 4종, 밝은 영역 계조, 미리보기와 원본 크기 JPEG, 원본 보존')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-raw-') as directory:
        run(Path(directory))
