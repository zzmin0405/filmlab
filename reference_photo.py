"""로컬 파일 또는 사용자가 붙여넣은 사진을 색감 분석용 sRGB로 변환한다."""

from io import BytesIO
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageGrab, ImageOps

import engine


MAX_PIXELS = 80_000_000
FORMATS = ('JPEG', 'PNG', 'WEBP', 'TIFF', 'BMP', 'GIF', 'AVIF')
TOO_LARGE = '참고 사진은 8,000만 화소 이하로 줄여 주세요.'


class ReferencePhotoError(ValueError):
    pass


def _check_size(size):
    width, height = size
    if min(width, height) <= 0:
        raise ReferencePhotoError('참고 사진이 비어 있어요.')
    if width * height > MAX_PIXELS:
        raise ReferencePhotoError(TOO_LARGE)


def _local(path):
    # 파일 존재 여부를 확인하기 전에 UNC 경로와 연결된 네트워크 드라이브를 거른다.
    if path.as_posix().startswith('//') or ':' in str(path)[len(path.drive):]:
        raise ReferencePhotoError('이 PC에 저장한 참고 사진을 선택하세요.')
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.absolute().anchor) == 4:
            raise ReferencePhotoError('네트워크 드라이브의 사진은 PC에 복사한 뒤 선택하세요.')
    return path


def read_clipboard():
    """붙여넣기 동작에서만 호출한다. 주소나 텍스트는 참고 사진으로 해석하지 않는다."""
    try:
        item = ImageGrab.grabclipboard()
        if isinstance(item, Image.Image):
            _check_size(item.size)
            return item.copy()
        if isinstance(item, list) and item:
            if len(item) != 1:
                raise ReferencePhotoError('참고할 사진 파일 한 장만 복사하세요.')
            return _local(Path(item[0]))
    except ReferencePhotoError:
        raise
    except Image.DecompressionBombError:
        raise ReferencePhotoError(TOO_LARGE) from None
    except Exception as exc:
        raise ReferencePhotoError('클립보드를 읽지 못했어요. 사진을 다시 복사해 주세요.') from exc
    raise ReferencePhotoError('이미지 주소 대신 사진 자체나 사진 파일 한 장을 복사하세요.')


def _raster(source, edge):
    _check_size(source.size)
    image = ImageOps.exif_transpose(source)
    profile = image.info.get('icc_profile')
    if image.mode.startswith('I;16'):
        image = Image.fromarray((np.asarray(image) >> 8).astype(np.uint8))
    if image.mode == 'La':
        image = image.convert('LA')
    transparent = (image.mode in ('LA', 'PA', 'RGBA', 'RGBa')
                   or 'transparency' in image.info
                   or (image.palette is not None and image.palette.mode.endswith('A')))
    if transparent:
        if image.mode != 'RGBA':
            image = image.convert('RGBA')
        box = image.getbbox()
        if box is None:
            raise ReferencePhotoError('참고 사진이 완전히 투명해요.')
        if box != (0, 0, *image.size):
            image = image.crop(box)
    elif image.mode not in ('CMYK', 'LAB', 'L', 'RGB'):
        image = image.convert('RGB')

    image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    if transparent:
        alpha = np.asarray(image.getchannel('A'))
        image = image.convert('RGB')
    if profile:
        try:
            image = ImageCms.profileToProfile(
                image, ImageCms.ImageCmsProfile(BytesIO(profile)),
                ImageCms.createProfile('sRGB'), outputMode='RGB')
        except (OSError, ValueError, ImageCms.PyCMSError):
            # 깨진 프로필은 편집기 기본 현상과 동일하게 무시한다.
            pass
    pixels = np.array(image if image.mode == 'RGB' else image.convert('RGB'), dtype=np.uint8)
    if transparent:
        # 내부가 뚫린 누끼의 빈 곳에는 가시 픽셀을 고르게 재표본화한다.
        missing = alpha == 0
        if missing.any():
            visible = pixels[~missing]
            if not len(visible):
                raise ReferencePhotoError('참고 사진에 보이는 영역이 너무 작아요.')
            pixels[missing] = visible[np.linspace(0, len(visible)-1, missing.sum(), dtype=int)]
    return pixels


def read_reference(value, edge=640):
    """원본을 보존하면서 긴 변이 edge 이하인 uint8 RGB 배열을 반환한다."""
    if type(edge) is not int or not 1 <= edge <= 4096:
        raise ReferencePhotoError('참고 사진의 분석 크기는 1~4,096픽셀로 지정하세요.')
    try:
        if isinstance(value, Image.Image):
            return _raster(value, edge)
        if not isinstance(value, Path):
            raise ReferencePhotoError('이 PC의 사진 파일이나 복사한 이미지를 사용하세요.')
        path = _local(value)
        if path.suffix.lower() in engine.RAW_EXT:
            _check_size(engine.source_dimensions(path))
            linear = engine.load_linear(path, edge=max(1700, edge))
            tone = engine.reference_lut(path, linear)
            pixels = engine.render(linear, engine.Settings(), tone=tone)
            return engine.fast_preview(pixels, edge=edge)
        with Image.open(path, formats=FORMATS) as source:
            _check_size(source.size)
            source.draft(None, (edge*2, edge*2))
            return _raster(source, edge)
    except ReferencePhotoError:
        raise
    except Image.DecompressionBombError:
        raise ReferencePhotoError(TOO_LARGE) from None
    except FileNotFoundError:
        raise ReferencePhotoError('참고 사진을 찾지 못했어요. 파일을 다시 선택하세요.') from None
    except Exception as exc:
        raise ReferencePhotoError('참고 사진을 열 수 없어요. 파일 손상 여부와 형식을 확인하세요.') from exc
