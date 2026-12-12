"""FilmLab에서 직접 조율한 필름 색감과 확산 필터 근사 프리셋."""

import cv2
import numpy as np


def build_film_stocks(Settings):
    """표시 이름과 별개로 look 식별자는 사진별 편집 기록에 저장된다."""
    return {
        'CineStill 800T': Settings(
            look='CineStill800T', temp=-15, tint=2, contrast=4, highlights=-5, shadows=4,
            saturation=-4, curve=(1, 23, 49, 76, 100), softness=13, grain=16, grain_size=29,
            halation=68, halation_radius=51, halation_threshold=82, halation_hue=12,
            bloom=18, bloom_radius=39, highlight_rolloff=27),
        'CineStill 400D': Settings(
            look='CineStill400D', temp=5, contrast=-5, highlights=-8, shadows=6,
            saturation=4, curve=(1, 25, 50, 76, 100), softness=11, grain=11, grain_size=21,
            halation=30, halation_radius=24, halation_threshold=86, halation_hue=31,
            bloom=13, bloom_radius=32, highlight_rolloff=32),
        'CineStill 50D': Settings(
            look='CineStill50D', temp=1, contrast=3, highlights=-4, shadows=2,
            saturation=3, curve=(0, 24, 50, 76, 100), softness=5, grain=4, grain_size=12,
            halation=14, halation_radius=17, halation_threshold=90, halation_hue=38,
            bloom=7, bloom_radius=24, highlight_rolloff=22),
        'Kodak Portra 400': Settings(
            look='KodakPortra400', temp=9, tint=3, contrast=-5, highlights=-10, shadows=5,
            saturation=-5, curve=(2, 26, 51, 75, 99), softness=16, grain=11, grain_size=21,
            highlight_rolloff=31),
        'Kodak Portra 800': Settings(
            look='KodakPortra800', temp=13, tint=5, contrast=3, highlights=-8, shadows=3,
            saturation=3, curve=(2, 23, 50, 77, 99), softness=14, grain=17, grain_size=28,
            highlight_rolloff=26),
        'Kodak Ektar 100': Settings(
            look='KodakEktar100', temp=3, tint=2, contrast=7, highlights=-5, shadows=-2,
            saturation=13, curve=(0, 23, 50, 77, 100), softness=5, grain=5, grain_size=13,
            highlight_rolloff=18),
        'Kodak ColorPlus 200': Settings(
            look='KodakColorPlus200', temp=16, tint=-1, contrast=-3, highlights=-8,
            saturation=-4, curve=(2, 24, 50, 76, 98), fade=4, softness=17,
            grain=14, grain_size=26, highlight_rolloff=20),
        'Fujifilm Superia X-TRA 400': Settings(
            look='FujiSuperia400', temp=-4, tint=-3, contrast=6, highlights=-5, shadows=-1,
            saturation=7, curve=(1, 22, 50, 76, 100), softness=9, grain=14, grain_size=24,
            highlight_rolloff=19),
        'Fujifilm Velvia 50': Settings(
            look='FujiVelvia50', contrast=10, highlights=-3, shadows=-4,
            saturation=19, curve=(0, 22, 50, 78, 100), softness=4, grain=4, grain_size=13,
            highlight_rolloff=12),
        'Fujifilm Pro 400H': Settings(
            look='FujiPro400H', temp=-2, tint=-1, contrast=-7, highlights=-9, shadows=7,
            saturation=-9, curve=(2, 27, 51, 75, 99), softness=14, grain=10, grain_size=21,
            highlight_rolloff=30),
        'Kodak Tri-X 400': Settings(
            look='KodakTriX400', contrast=12, highlights=-5, shadows=-5,
            curve=(1, 21, 50, 79, 100), softness=8, grain=20, grain_size=31,
            highlight_rolloff=18),
        'Ilford HP5 Plus': Settings(
            look='IlfordHP5Plus', contrast=2, highlights=-7, shadows=5,
            curve=(2, 25, 50, 76, 99), softness=11, grain=16, grain_size=27,
            highlight_rolloff=26),
        'Black Mist': Settings(
            look='BlackMist', bloom=34, bloom_radius=55, highlight_rolloff=22),
    }


# 각 행의 합을 1로 맞춰 회색축은 유지하고 색상 간 분리만 조정한다.
# 흑백은 필름별로 적색과 청색에 다른 가중치를 준다.
_MIX = {
    'CineStill800T':     ((1.05, -.03, -.02), (.02, .94, .04), (-.02, .06, .96)),
    'CineStill400D':     ((.99, .03, -.02), (.03, .97, 0), (.01, .04, .95)),
    'CineStill50D':      ((1.01, 0, -.01), (.01, .98, .01), (-.01, .03, .98)),
    'KodakPortra400':    ((.94, .09, -.03), (.05, .94, .01), (.02, .08, .90)),
    'KodakPortra800':    ((.98, .06, -.04), (.06, .92, .02), (.05, .03, .92)),
    'KodakEktar100':     ((1.04, -.03, -.01), (.01, 1.01, -.02), (.02, -.05, 1.03)),
    'KodakColorPlus200': ((.92, .13, -.05), (.06, .96, -.02), (.03, .10, .87)),
    'FujiSuperia400':    ((.99, -.03, .04), (-.02, .98, .04), (-.03, .08, .95)),
    'FujiVelvia50':      ((1.02, -.05, .03), (.01, 1.02, -.03), (-.04, .03, 1.01)),
    'FujiPro400H':       ((.96, -.02, .06), (.03, .92, .05), (-.01, .12, .89)),
    'KodakTriX400':      ((.34, .57, .09),) * 3,
    'IlfordHP5Plus':     ((.26, .60, .14),) * 3,
}

# sRGB 8비트 기준 중저명도에서의 최대 색 편차. 검정과 흰색에서는 0으로 줄인다.
_SHADOW_TINT = {
    'CineStill800T': (-5, 3, 6),
    'CineStill400D': (-1, 1, 2),
    'KodakPortra400': (-2, 1, 2),
    'KodakPortra800': (-1, -1, 4),
    'KodakColorPlus200': (3, 2, -3),
    'FujiSuperia400': (-3, 3, 2),
    'FujiPro400H': (-2, 2, 3),
}
_LUMA = np.array([[.2126, .7152, .0722]], np.float32)


def apply_film_stock(rgb, look):
    """렌더링 중인 RGB 작업 버퍼에 색을 입힌다. 확산 필터와 기존 룩은 그대로 둔다."""
    if look not in _MIX:
        return rgb
    matrix = np.asarray(_MIX[look], np.float32)
    tint = _SHADOW_TINT.get(look)
    if tint is not None:
        tint = np.asarray(tint, np.float32) / 255
    if not rgb.flags.writeable or not rgb.flags.c_contiguous:
        rgb = rgb.copy()
    # 원본 해상도에서 임시 버퍼가 전체 이미지 크기로 늘어나지 않게 행 단위로 처리한다.
    for start in range(0, len(rgb), 256):
        block = rgb[start:start+256]
        block[:] = cv2.transform(block, matrix)
        if tint is not None:
            y = cv2.transform(block, _LUMA)
            np.clip(y, 0, 1, out=y)
            weight = 6.75 * y * (1-y)**2  # y=1/3에서 최대 1
            block += weight[..., None] * tint
    return rgb
