"""자동 필름 현상 전용의 미세 대비 완화와 입자 합성."""

import cv2
import numpy as np


_LUMA = np.array([[.2126, .7152, .0722]], np.float32)
_BLOCK = 512 * 1024


def soften_film(frame, softness, scale):
    """밝기의 미세한 차이만 줄여 큰 경계와 색차를 보존한다."""
    if softness <= 0:
        return frame
    h, w = frame.shape[:2]
    sigma = max(.36, (.54 + .009 * softness) * scale)
    pad = int(np.ceil(3 * sigma))
    kernel = (2 * pad + 1,) * 2
    mix = np.float32(.85 * softness / (31 + softness))
    limit = np.float32((.05 + .00032 * softness)**2)
    rows = max(pad, _BLOCK // w)
    previous = None
    for start in range(0, h, rows):
        end = min(start + rows, h)
        top = max(0, start - pad)
        light = cv2.transform(frame[top:end + pad], _LUMA)
        # 직전 띠의 이미 처리한 경계 대신 원래 명도를 사용한다.
        if previous is not None:
            light[:pad] = previous
        if end < h:
            previous = light[end - top - pad:end - top].copy()
        mean = cv2.GaussianBlur(light, kernel, sigma)
        variance = cv2.GaussianBlur(light * light, kernel, sigma) - mean * mean
        region = slice(start - top, end - top)
        # 국소 분산이 큰 윤곽선에서는 섞는 비율을 부드럽게 낮춘다.
        delta = (mean[region] - light[region]) * (mix * limit)
        delta /= np.maximum(variance[region], 0) + limit
        frame[start:end] += cv2.cvtColor(delta, cv2.COLOR_GRAY2RGB)
    return frame


def _layer(rng, h, w, period):
    """같은 종횡비에서는 출력 해상도가 달라도 입자 위치를 공유한다."""
    step = max(1., period)
    grid = rng.standard_normal((max(1, round(h / step)), max(1, round(w / step))),
                               dtype=np.float32)
    grid -= grid.mean()
    return grid


def _sample(grid, h, w, start, rows):
    if grid.shape == (h, w):
        return grid[start:start + rows].copy()
    # 전체 사진을 확대했을 때와 같은 좌표에서 현재 띠만 읽는다.
    sy, sx = grid.shape[0] / h, grid.shape[1] / w
    transform = np.array([[sx, 0, .5 * sx - .5], [0, sy, (start + .5) * sy - .5]])
    return cv2.warpAffine(grid, transform, (w, rows), borderMode=cv2.BORDER_REFLECT_101,
                          flags=cv2.WARP_INVERSE_MAP | cv2.INTER_CUBIC)


def grain_film(frame, grain, grain_size, scale, seed):
    """한 장의 고정된 입자 무늬를 두 크기로 겹치고 색과 밝기에 맞게 조절한다."""
    if grain <= 0:
        return frame
    h, w = frame.shape[:2]
    rng = np.random.default_rng(seed)
    period = (.78 + .017 * grain_size) * scale
    fine = _layer(rng, h, w, period)
    coarse = _layer(rng, h, w, period * 2.24)
    strength = np.float32(grain * .0005 * min(1., np.sqrt(scale)))
    rows = max(1, _BLOCK // w)
    for start in range(0, h, rows):
        part = frame[start:start + rows]
        small = _sample(fine, h, w, start, len(part))
        large = _sample(coarse, h, w, start, len(part))
        # 작은 입자가 고르게 흩뿌려진 느낌을 줄이기 위해 밀도를 조금씩 바꾼다.
        noise = small * (.91 + .10 * large) + .44 * large
        light = np.clip(cv2.transform(part, _LUMA), 0, 1)
        response = 4 * light * (1 - light) * (1.12 - .24 * light)
        noise = np.clip(noise, -3, 3) * response * strength
        # 세 채널이 같은 무늬를 공유하되 포화된 채널은 반응을 약하게 한다.
        dye = 1 - .88 * (part - .5)**2
        np.maximum(dye, .78, out=dye)
        part += dye * cv2.cvtColor(noise, cv2.COLOR_GRAY2RGB)
    return frame
