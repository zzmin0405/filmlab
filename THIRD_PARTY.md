# 외부 구성요소

FilmLab 소스는 [MIT](LICENSE)로 제공합니다. 외부 구성요소에는 각각의 이용 조건이 적용됩니다.

## 설치 시 받는 구성요소

- 기본 설치는 [NumPy](https://github.com/numpy/numpy), [Pillow](https://github.com/python-pillow/Pillow), [OpenCV Python](https://github.com/opencv/opencv-python), [rawpy](https://github.com/letmaik/rawpy)를 사용합니다. Python/Tk와 [rawpy가 사용하는 LibRaw](https://github.com/letmaik/rawpy/blob/main/LICENSE.LibRaw)도 각 프로젝트의 라이선스를 따릅니다.
- 선택 기능인 배경 제거는 [ONNX Runtime](https://github.com/microsoft/onnxruntime)과 [U²-Net](https://github.com/xuebinqin/U-2-Net) 경량 모델을 사용합니다. `setup-cutout.cmd`는 [rembg 릴리스](https://github.com/danielgatis/rembg/releases/tag/v0.0.0)에서 모델을 내려받고 SHA-256을 확인합니다. 모델 가중치와 패키지 바이너리는 이 저장소에 포함하지 않습니다.

## 포함된 자료

- `Alpine-Lake.png`는 절차적으로 생성한 체험용 이미지입니다.
- `assets/clipabay.npz`에는 Black Ribbon Studios의 [Clipabay Free LUTs](https://clipabay.com/free-luts) 16종을 압축한 색상 격자가 들어 있습니다. 제공자가 명시한 조건은 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)입니다. [원본 출처 및 고지](assets/clipabay.txt)에서 세부 내용을 확인할 수 있습니다.
- 필름과 스캐너 조합, 후지 레시피와 라이카 룩은 FilmLab의 자체 근사치입니다. [참고자료](GUIDE.md)를 확인하세요. Lightroom 프로필, 카메라 제조사의 공식 LUT, 글꼴 파일은 포함하지 않습니다. FilmLab은 언급한 제조사나 플랫폼과 제휴하지 않습니다.
