"""필름의 빛 번짐과 하이라이트 압축. RGB 순서의 현상 작업 버퍼에 적용한다."""

import cv2
import numpy as np


_LUMA = np.array([[.2126, .7152, .0722]], np.float32)


def _rgb(mask):
    return cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)


def _peak(rgb):
    return np.maximum(np.maximum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])


def _sources(rgb, s):
    # 색이 있는 간판도 반응하도록 밝기에 최대 채널을 일부 반영한다.
    y = cv2.transform(rgb, _LUMA)
    peak = _peak(rgb)
    light = y * .55 + peak * .45
    red = mist = None
    if s.halation:
        # 경계에서 갑자기 효과가 켜지지 않도록 완만한 문턱을 둔다.
        t = np.clip((light - s.halation_threshold * .01 + .04) / .19, 0, 1)
        red = t * t * (3 - 2 * t)
    if s.bloom:
        t = np.clip((light - .47) / .53, 0, 1)
        mist = np.clip(rgb, 0, 1) * _rgb(t * t)
    return red, mist, y, peak


def _diffuse(source, sigma):
    # 좁은 중심부와 넓은 꼬리를 섞는다. 큰 반경은 축소한 공간에서 계산한다.
    h, w = source.shape[:2]
    factor = max(1, round(sigma / 3))
    if factor > 1:
        source = cv2.resize(source, (max(1, round(w / factor)), max(1, round(h / factor))),
                            interpolation=cv2.INTER_AREA)
        sigma /= factor
    near = cv2.GaussianBlur(source, (0, 0), max(.48, sigma * .65))
    far = cv2.GaussianBlur(source, (0, 0), max(.85, sigma * 1.85))
    cv2.addWeighted(near, .65, far, .35, 0, dst=near)
    return cv2.resize(near, (w, h)) if factor > 1 else near


def _reduce(source, step):
    # 끝부분을 정수 배수로 맞춰 모든 띠의 픽셀 중심을 일치시킨다.
    h, w = source.shape[:2]
    if h % step or w % step:
        source = cv2.copyMakeBorder(source, 0, -h % step, 0, -w % step, cv2.BORDER_REPLICATE)
    return cv2.resize(source, None, fx=1 / step, fy=1 / step, interpolation=cv2.INTER_AREA)


def _maps(rgb, s, step, rows):
    if step == 1:
        return _sources(rgb, s)
    # 작은 광원이 축소 과정에서 사라지지 않도록 원본에서 먼저 검출한다.
    # 광원 지도만 축소해 보관하고 원본 크기 작업은 띠 단위로 제한한다.
    reds, mists = [], []
    for start in range(0, len(rgb), rows):
        red, mist, _, _ = _sources(rgb[start:start + rows], s)
        if s.halation:
            reds.append(_reduce(red, step))
        if s.bloom:
            mists.append(_reduce(mist, step))
    return (np.concatenate(reds) if reds else None,
            np.concatenate(mists) if mists else None, None, None)


def _expand(field, start, height, width, step):
    if step == 1:
        return field[start:start + height]
    # 선형 보간에 필요한 위아래 한 줄씩을 포함해 띠 사이의 이음새를 없앤다.
    top = max(0, start // step - 1)
    bottom = (start + height + step - 1) // step + 1
    pixels = cv2.resize(field[top:bottom], None, fx=step, fy=step)
    offset = start - top * step
    return pixels[offset:offset + height, :width]


def _rolloff(rgb, peak, strength):
    # 가장 밝은 채널에 부드러운 어깨 곡선을 적용하고 같은 비율로 RGB를 줄인다.
    span = .45 * strength * .01
    excess = np.maximum(peak - (1 - span), 0)
    gain = 1 + (span * np.tanh(excess / span) - excess) / np.maximum(peak, .01)
    rgb *= _rgb(gain)


def apply_film_effects(rgb, s, scale=1.0):
    """비선형 float32 RGB 작업 버퍼를 제자리에서 보정한다. scale은 긴 변 / 1700."""
    if not (s.halation or s.bloom or s.highlight_rolloff):
        return rgb

    h, w = rgb.shape[:2]
    step = max(1, round(scale))
    rows = max(1, 524288 // (w * step)) * step
    if not (s.halation or s.bloom):
        for start in range(0, h, rows):
            part = rgb[start:start + rows]
            _rolloff(part, _peak(part), s.highlight_rolloff)
        return rgb

    maps = _maps(rgb, s, step, rows)
    if s.halation:
        halo = _diffuse(maps[0], (1.3 + .10 * s.halation_radius) * scale / step)
        tint = np.array([[1], [.08 + .0045 * s.halation_hue], [.055]], np.float32)
    if s.bloom:
        bloom = _diffuse(maps[1], (2.4 + .24 * s.bloom_radius) * scale / step)

    for start in range(0, h, rows):
        part = rgb[start:start + rows]
        if step == 1:
            red, mist, y, peak = (m[start:start + rows] if m is not None else None for m in maps)
        else:
            red, mist, y, peak = _sources(part, s)
        if s.highlight_rolloff:
            _rolloff(part, peak, s.highlight_rolloff)
        dark = 1 - np.clip(y, 0, 1)
        # 광원 자체를 빼서 평평한 밝은 면은 유지하고 어두운 쪽에만 빛을 더한다.
        if s.halation:
            spread = _expand(halo, start, len(part), w, step)
            glow = np.maximum(spread - red, 0) * dark * dark * (s.halation * .013)
            part += cv2.transform(glow, tint)
        if s.bloom:
            spread = _expand(bloom, start, len(part), w, step)
            part += np.maximum(spread - mist, 0) * _rgb(dark * (s.bloom * .01))
    return rgb
