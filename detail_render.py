"""편집창의 고해상도 미리보기와 실제 픽셀 보기를 위한 단일 작업자."""

from concurrent.futures import CancelledError
from pathlib import Path

from PIL import Image

import engine


class DetailRenderer:
    """같은 작업자에서 순서대로 호출한다. 보정 전 선형 원본 한 장만 보관한다."""

    def __init__(self):
        self.clear()

    def clear(self):
        self._key = self._size = self._linear = self._lens = None

    @property
    def native_allowed(self):
        return self._size is not None and self._size[0] * self._size[1] <= 45_000_000

    def _load(self, path, native):
        stat = path.stat()
        key = (path, stat.st_mtime_ns, stat.st_size)
        if key != self._key:
            self.clear()
            self._size = engine.source_dimensions(path)
            self._key = key

        w, h = self._size
        large = not self.native_allowed
        if large and native:
            raise ValueError('4,500만 화소보다 큰 파일은 화면 맞춤으로 확인하세요.')
        if self._linear is None:
            if large:
                # RAW는 반해상도로 현상한다. 일반 이미지도 선형 변환 전에 크기를 제한한다.
                limit = min(6000, (max(w, h) + 1) // 2)
                linear = engine.load_linear(path, edge=limit, half=True)
            else:
                linear = engine.load_linear(path)
            self._lens = engine.parse_sony_lens(path)
            self._linear = linear.view()
            self._linear.flags.writeable = False
        return self._linear

    def render(self, source, settings, tone, *, edge=None, before=False, cancel=None):
        """렌즈, 기하, 자르기를 순서대로 반영하고 요청한 긴 변까지 축소해 현상한다."""
        if edge is not None and edge < 1:
            raise ValueError('미리보기의 긴 변은 1픽셀 이상이어야 해요.')
        path = Path(source).absolute()
        linear = self._load(path, edge is None)
        # RAW를 읽는 중에 사진이나 보정이 바뀌었다면 비싼 렌즈 보정과 현상은 생략한다.
        if cancel is not None and cancel.is_set():
            raise CancelledError
        if before:
            settings = engine.Settings(profile=settings.profile, crop_box=settings.crop_box,
                                       crop_ratio=settings.crop_ratio, lens_auto=False)
        if settings.profile != 'Standard':
            tone = None
        if settings.lens_auto and self._lens is not None:
            linear = engine.sony_lens_correct(linear, self._lens)
        if cancel is not None and cancel.is_set():
            raise CancelledError
        linear = engine.apply_geometry(linear, settings)
        h, w = linear.shape[:2]
        x, y, r, b = engine.crop_pixels((w, h), settings.crop_box,
                                        engine.CROP_RATIOS.get(settings.crop_ratio))
        linear = linear[y:b, x:r]
        if edge is not None:
            linear = engine.fast_preview(linear, edge=edge)
        if cancel is not None and cancel.is_set():
            raise CancelledError
        pixels = engine.render(linear, settings, engine.seed_for(path), tone, aligned=True)
        return Image.fromarray(pixels)
