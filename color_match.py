"""장면이 다른 두 sRGB 사진에서 밝기별 색감 차이를 추정하고 재사용한다."""

from functools import lru_cache

import numpy as np
from PIL import Image, ImageFilter


# OKLab의 선형 RGB → LMS, 세제곱근 LMS → 밝기·색도 변환 행렬.
_LMS = np.array([[.41222147, .53633254, .05144599],
                 [.21190350, .68069955, .10739696],
                 [.08830246, .28171884, .62997870]], np.float32)
_LAB = np.array([[.21045426, .79361779, -.00407205],
                 [1.97799850, -2.42859221, .45059371],
                 [.02590404, .78277177, -.80867577]], np.float32)
_RGB = np.linalg.inv(_LMS)
_CUBE = np.linalg.inv(_LAB)
_AXIS = np.linspace(0, 1, 9)
_RANGES = {'tone': (-.08, .06), 'a': (-.06, .06), 'b': (-.06, .06), 'sat': (.25, 1.4)}


def _linear(rgb):
    return np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)


def _lab(linear):
    return np.cbrt(linear @ _LMS.T) @ _LAB.T


def _check_rgb(pixels):
    if (not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or
            pixels.ndim != 3 or pixels.shape[2] != 3 or not pixels.size):
        raise ValueError('비어 있지 않은 8비트 RGB 사진이 필요해요.')


def _profile(rgb):
    # 같은 명도 순위에 있는 영역을 비교해 구도나 광원 위치에 의존하지 않는다.
    table = _linear(np.arange(256, dtype=np.float32) / 255)
    lab = _lab(table[rgb.reshape(-1, 3)])
    light, a, b = lab.T
    levels = np.percentile(light, [5, 16, 32, 50, 68, 84, 95])
    chroma2 = a*a + b*b
    # 강한 고유색이 있는 물체보다 회색에 가까운 물체의 색 치우침을 우선한다.
    neutral = 1 / (1 + (chroma2 / .055**2)**2)
    bounded = np.minimum(chroma2, .18**2)
    tints, saturation = [], []
    for center in levels:
        weight = np.exp(-.5 * ((light - np.float32(center)) / .10)**2)
        mass = weight.sum()
        saturation.append(np.sqrt((weight * bounded).sum() / mass))
        weight *= neutral
        # 중성색 표본이 적은 구역에서는 색 이동량도 줄인다.
        denominator = max(weight.sum(), mass * .24)
        tints.append([(weight * a).sum() / denominator, (weight * b).sum() / denominator])
    # 원색이 고르게 섞인 장면은 중성색만으로 조명색을 놓치기 쉬워 전체 평균도 반영한다.
    mean = np.array([a.mean(), b.mean()])
    diversity = np.hypot(a.std(), b.std())
    mix = .55 * np.clip((diversity - .04) / .08, 0, 1) * np.clip(1.8 - np.linalg.norm(mean) * 12, 0, 1)
    tints = np.array(tints) * (1 - mix) + mean * mix
    mono = np.percentile(chroma2, 99) < .003**2
    return levels, tints, np.array(saturation), mono


def build_match(source_rgb, reference_rgb):
    """사진이나 경로 없이 비파괴 편집 기록에 넣을 숫자 모델을 만든다."""
    _check_rgb(source_rgb)
    _check_rgb(reference_rgb)
    src, tint, sat, gray = _profile(source_rgb)
    ref, target, color, mono = _profile(reference_rgb)
    # 단색과 좁은 명도 분포에서 과도한 대비 확장 또는 색 소실을 막는다.
    confidence = min(1., np.ptp(src) / .24, np.ptp(ref) / .24)
    tone = np.clip((ref - src) * .44, -.072, .05) * confidence
    gain = np.clip(((color + .014) / (sat + .014)) ** .72, .30, 1.35)
    gain = 1 + (gain - 1) * confidence
    delta = (target - tint * gain[:, None]) * (.22 + .68 * confidence)
    delta /= np.maximum(1, np.linalg.norm(delta, axis=1, keepdims=True) / .048)

    # 편집 기록에는 고정된 밝기 9곳의 보정량만 남긴다.
    blend = np.exp(-.5 * ((_AXIS[:, None] - src) / .125)**2)
    blend /= blend.sum(axis=1, keepdims=True)
    tone = blend @ tone
    tone *= np.minimum(1, 5 * np.minimum(_AXIS, 1 - _AXIS))
    a, b = (blend @ delta).T
    # 명암이 비슷한 두 색만 담긴 사진도 흑백 참고의 의도를 온전히 반영한다.
    mono_amount = min(1., np.ptp(ref) / .08) if mono and not gray else 0.
    return dict(version=1, tone=tone.round(6).tolist(), a=a.round(6).tolist(),
                b=b.round(6).tolist(), sat=(blend @ gain).round(6).tolist(),
                mono=round(float(mono_amount), 6))


def validate_match(value):
    """불러온 편집 기록의 형태와 수치 범위를 확인한다."""
    if type(value) is not dict or value.keys() != {'version', 'mono', *_RANGES}:
        return False
    if type(value['version']) is not int or value['version'] != 1:
        return False
    if type(value['mono']) not in (int, float) or not 0 <= value['mono'] <= 1:
        return False
    for key, (low, high) in _RANGES.items():
        row = value[key]
        if type(row) is not list or len(row) != len(_AXIS):
            return False
        if any(type(n) not in (int, float) or not low <= n <= high for n in row):
            return False
    return True


def _to_rgb(lab, change):
    linear = ((lab @ _CUBE.T)**3) @ _RGB.T
    # 색역 경계에 접근하면 동일 밝기의 무채색 방향으로 채도를 부드럽게 줄인다.
    neutral = np.clip(lab[:, :1], 0, 1)**3
    reach = np.maximum((neutral - linear.min(1, keepdims=True)) / np.maximum(neutral, 1e-8),
                       (linear.max(1, keepdims=True) - neutral) / np.maximum(1-neutral, 1e-8))
    width = np.clip(change, 1e-7, .04)
    excess = np.maximum(reach - (1 - width), 0)
    scale = 1 - (excess / (width + excess)) * (excess / np.maximum(reach, 1e-8))
    linear = np.clip(neutral + (linear-neutral) * scale, 0, 1)
    return np.where(linear <= .0031308, linear * 12.92, 1.055 * linear**(1/2.4) - .055)


@lru_cache(maxsize=8)
def _lut(tone, a, b, sat, mono, amount):
    # Pillow의 표는 빨강 채널이 가장 빠르게 변한다.
    axis = np.linspace(0, 1, 33, dtype=np.float32)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing='ij')
    grid = np.stack((red, green, blue), axis=-1).reshape(-1, 3)
    lab = _lab(_linear(grid))
    original = lab.copy()
    light, x, y = lab.T
    chroma = np.hypot(x, y)
    # 따뜻한 중간 명도 피부색 부근은 과한 색 이동과 과포화를 억제한다.
    warm = (.75*x + .66*y) / np.maximum(chroma, .0001)
    skin = np.clip((warm - .75) * 5, 0, 1) * np.clip((chroma - .02) * 20, 0, 1)
    skin *= np.exp(-((light - .67) / .27)**2)
    protect = 1 - .66 * skin
    shift = np.interp(light, _AXIS, sat) - 1
    gain = 1 + np.where(shift > 0, shift / (1 + (chroma / .11)**3), shift) * protect
    tint = np.minimum(1, np.minimum(light / .25, (1-light) / .17))
    tint *= protect / (1 + (chroma / .13)**2)
    for channel, shifts in ((x, a), (y, b)):
        target = channel * gain + tint * np.interp(light, _AXIS, shifts)
        channel[:] = target * (1-mono)
    light += np.interp(light, _AXIS, tone)
    rgb = _to_rgb(lab, np.linalg.norm(lab - original, axis=1, keepdims=True))
    if mono == 1:
        rgb[:, 1:] = rgb[:, :1]
    if amount < 1:
        rgb = grid + (rgb - grid) * amount
    return ImageFilter.Color3DLUT(len(axis), rgb)


def apply_match(pixels, model, strength):
    """같은 모델과 강도로 미리보기와 내보내기에 동일한 색 변환을 적용한다."""
    _check_rgb(pixels)
    if not validate_match(model):
        raise ValueError('저장된 참고 색감 정보가 올바르지 않아요.')
    if not 0 <= strength <= 100:
        raise ValueError('참고 색감 강도는 0에서 100 사이여야 해요.')
    if not strength or (not model['mono'] and all(not any(model[k]) for k in ('tone', 'a', 'b'))
                        and all(g == 1 for g in model['sat'])):
        return pixels
    lut = _lut(*(tuple(model[k]) for k in _RANGES), model['mono'], strength / 100)
    result = np.empty_like(pixels)
    # 원본 크기에서 Pillow 임시 버퍼가 사진 전체를 여러 번 복제하지 않게 한다.
    rows = max(1, 2097152 // pixels.shape[1])
    for start in range(0, len(pixels), rows):
        result[start:start+rows] = np.asarray(Image.fromarray(pixels[start:start+rows]).filter(lut))
    return result
