"""장면 선형 RGB에서 시작하는 컬러 네거티브 및 스캔 색감 근사."""

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np


@dataclass(frozen=True)
class Negative:
    name: str
    scanner: str
    subject: str
    # 선형 노광량에 대응하는 최종 인화 밝기, 색 분리, 암부와 밝은 쪽의 색 편차.
    response: tuple
    matrix: tuple
    shadow: tuple
    light: tuple


# 제조사 측정치가 아닌 FilmLab 자체 조율값이다. 1을 넘는 노광량도 곡선에 포함해
# 노출이나 화이트밸런스를 올렸을 때 밝은 채널이 일찍 잘리지 않도록 한다.
_EXPOSURE = (0, .001, .004, .012, .025, .05, .10, .18, .36, .58, .80, 1, 1.5, 2, 3, 5, 16)
NEGATIVES = {
    'NegPortra400': Negative(
        'Portra 400', 'Frontier', '부드러운 인물',
        (7, 10, 17, 30, 44, 62, 91, 124, 167, 199, 217, 227, 240, 247, 251, 253, 254),
        ((.954, .076, -.030), (.045, .935, .020), (.017, .077, .906)),
        (-3, 2, 3), (10, 2, -5)),
    'NegGold200': Negative(
        'Gold 200', 'Noritsu', '따뜻한 여행',
        (5, 8, 14, 26, 39, 58, 87, 122, 168, 201, 220, 229, 241, 248, 252, 254, 255),
        ((1.015, .085, -.100), (.032, 1.008, -.040), (-.032, .087, .945)),
        (4, 1, -6), (15, 5, -12)),
    'NegSuperia400': Negative(
        'Superia 400', 'Frontier', '청록빛 거리',
        (4, 7, 13, 24, 37, 54, 83, 119, 165, 199, 219, 229, 241, 248, 252, 254, 255),
        ((1.028, -.075, .047), (-.037, 1.005, .032), (-.026, .111, .915)),
        (-6, 4, 6), (-4, 5, 1)),
    'Neg800T': Negative(
        'CineStill 800T', 'Noritsu', '네온과 야경',
        (4, 7, 12, 22, 35, 53, 81, 115, 163, 198, 219, 230, 242, 249, 252, 254, 255),
        ((1.072, -.042, -.030), (.022, .946, .032), (-.037, .036, 1.001)),
        (-9, 4, 12), (-7, 1, 8)),
}


def build_negative_looks(settings):
    # 색과 밝기는 위 현상 곡선에서 만든다. 편집 슬라이더에는 조절할 질감과 광원 효과만 넣는다.
    treatments = {
        'NegPortra400': dict(softness=17, grain=10, grain_size=22, bloom=7, bloom_radius=30),
        'NegGold200': dict(softness=15, grain=12, grain_size=24, bloom=9, bloom_radius=27,
                           halation=9, halation_threshold=83, halation_hue=31),
        'NegSuperia400': dict(softness=12, grain=11, grain_size=22, bloom=5, bloom_radius=23),
        'Neg800T': dict(softness=15, grain=14, grain_size=28, bloom=15, bloom_radius=38,
                        halation=63, halation_radius=49, halation_threshold=75, halation_hue=12),
    }
    return {f'{film.name} · {film.scanner}': settings(look=key, **treatments[key])
            for key, film in NEGATIVES.items()}


@dataclass(frozen=True)
class Scene:
    ev: float
    fill: float
    glow: float


def meter_scene(linear, camera_tone=None):
    """슬라이더를 적용하기 전 구도를 측광해 수동 노출과 자동 현상이 서로 상쇄되지 않게 한다."""
    h, w = linear.shape[:2]
    scale = min(1., 288 / max(h, w))
    if scale < 1:
        linear = cv2.resize(linear, (max(1, round(w*scale)), max(1, round(h*scale))),
                            interpolation=cv2.INTER_AREA)
    y = cv2.transform(linear, np.array([[.2126, .7152, .0722]], np.float32))
    low, mid, high, peak = np.percentile(y, (12, 50, 90, 99.5))
    # 야경의 검은 배경이나 설경의 흰색을 중간 회색으로 끌어오지 않는다.
    dark = np.clip((.08 - mid) / .075, 0, 1)
    night = dark * np.clip((.22 - high) / .17, 0, 1)
    ev = .18 * np.log2(.15 / max(.015, mid))
    if camera_tone is not None:
        # 카메라 JPEG는 중간 밝기의 참고값만 사용한다. 픽셀에 표준 현상 곡선을 먼저 씌우지 않는다.
        sample = np.clip(mid, .04, .32)
        code = 1.055 * sample**(1/2.4) - .055
        display = float(camera_tone[round(code * (len(camera_tone)-1))])
        ev += np.clip(1.1 * np.log2((display+.055)/(code+.055)), -.16, .32)
    gain_limit = .50 - .36 * night - .18 * np.clip((peak-.62)/.36, 0, 1)
    ev = np.clip(ev, -.30, max(.06, gain_limit))
    fill = np.clip((.047-low)/.045, 0, 1) * np.clip((peak-.26)/.5, 0, 1)
    # 넓은 흰 배경보다 어두운 곳의 작은 광원에 더 강하게 반응한다.
    glow = 1 - .44 * np.clip((float((y > .57).mean())-.02)/.28, 0, 1)
    return Scene(float(ev), float(fill), float(glow))


@lru_cache(maxsize=4)
def _response(look):
    """로그 노광 축에서 완만하게 이은 곡선을 한 번만 계산한다."""
    film = NEGATIVES[look]
    stops = np.log2(np.array(_EXPOSURE) + .001)
    axis = np.linspace(stops[0], stops[-1], 4097)
    values = np.interp(axis, stops, film.response)
    distance = np.arange(-144, 145) * (axis[1] - axis[0])
    kernel = np.exp(-.5 * (distance/.16)**2)
    smooth = np.convolve(np.pad(values, 144, mode='edge'), kernel/kernel.sum(), mode='valid')
    # x/(1+x) 로 색을 찾아 암부에 더 많은 표본을 배정한다.
    u = np.arange(65536, dtype=np.float64)
    x = u / np.maximum(1, 65535-u)
    return (np.interp(np.log2(x+.001), axis, smooth) / 255).astype(np.float32)


def develop_negative(rgb, look, scene):
    """화이트밸런스를 반영한 선형 작업 버퍼에 필름 응답과 스캐너 색을 적용한다."""
    film = NEGATIVES[look]
    lut = _response(look)
    matrix = np.asarray(film.matrix, np.float32)
    shadow = np.asarray(film.shadow, np.float32) / 255
    light = np.asarray(film.light, np.float32) / 255
    luma = np.array([[.2126, .7152, .0722]], np.float32)
    rows = max(1, 393216 // rgb.shape[1])
    for start in range(0, len(rgb), rows):
        block = rgb[start:start+rows]
        block *= 2**scene.ev
        # 감광층별로 밝은 부분의 기울기가 줄어들며 강한 채도의 빛도 점차 부드러워진다.
        index = (block * 65535 / (1 + block) + .5).astype(np.int32)
        block[:] = cv2.transform(lut[index], matrix)
        y = cv2.transform(block, luma)
        np.clip(y, 0, 1, out=y)
        weight = 4 * y * (1-y)
        toe = weight * (1-y)
        shoulder = weight * y
        lift = .026 * scene.fill * toe
        for c in range(3):
            block[..., c] += lift + 1.5 * (shadow[c]*toe + light[c]*shoulder)
    return rgb
