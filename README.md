# FilmLab

**사진을 업로드하지 않고, RAW 현상부터 필름 톤과 게시용 내보내기까지.**

FilmLab은 **Windows x64용 로컬 사진 편집기**입니다. 계정·API 키·서버가 필요 없고, 편집은 PC에서 처리합니다. 아직 체험판이며 Lightroom이나 카메라 제조사의 공식 프로필을 포함하지 않습니다.

## 1분 체험

1. [Python 3.13 x64](https://www.python.org/downloads/windows/)를 설치합니다. 설치 화면에서 **Add Python to PATH**를 선택합니다.
2. 저장소를 내려받아 압축을 풀고 `setup.cmd`를 실행합니다. 기본 편집에 필요한 패키지를 설치합니다.
3. `FilmLab.cmd`를 실행하고 **샘플로 시작**을 누릅니다. **기본 → 필름 자동 현상**에서 필름을 고른 뒤 **비교 슬라이더**로 확인해 보세요.

| 기능 | 사용법 |
|---|---|
| RAW 현상 | Sony ARW와 DNG 등 RAW를 열 수 있습니다. 지원 여부는 카메라와 압축 방식에 따라 다릅니다. Sony 렌즈 보정은 RAW에 필요한 데이터가 있을 때만 적용됩니다. |
| 필름 자동 현상 | Portra 400, Gold 200, Superia 400, CineStill 800T 중 하나를 고르면 사진 밝기에 맞춰 현상합니다. 별도로 필름 룩 12종 비교, 할레이션·블룸, Clipabay 색감 16종을 지원합니다. |
| 참고 사진 색감 | 사진을 열고 브라우저에서 이미지를 복사해 **Ctrl+V**로 붙여넣거나 파일을 선택합니다. 참고 사진의 색조와 채도를 분석해 적용하고 강도를 조절할 수 있습니다. |
| 선별과 일괄 작업 | **G**로 격자를 열고 **P**로 선택, **X**로 제외, **U**로 표시를 지웁니다. 선택한 여러 장에 필름만 복사하거나 개별 보정을 유지해 내보낼 수 있습니다. |
| 구도와 확대 | 자르기, 기울기와 원근 조절을 지원합니다. 휠 확대 후 자동으로 고화질 화면을 표시하고 **1:1 픽셀**에서 위치를 유지한 채 편집할 수 있습니다. 1:1은 최대 4,500만 화소까지 지원합니다. |
| 배경 제거 | 선택 기능입니다. `setup-cutout.cmd`로 ONNX Runtime과 모델을 설치한 뒤 브러시로 복구·제거하고 투명 PNG로 저장합니다. |
| 공유용 저장 | 인스타 JPG·디시 WebP·맞춤 픽셀 크기와 JPG 품질을 지정합니다. 소셜 플랫폼의 업로드 후 재압축까지 보장하지는 않습니다. |

원본 사진은 덮어쓰지 않습니다. 사진별 편집 기록과 선별 표시는 PC에만 저장합니다. 참고 사진의 이미지나 경로는 편집 기록에 남기지 않습니다. 포함된 산·호수 샘플은 절차적으로 생성한 PNG입니다.

기본 패키지와 선택 모델 설치에 인터넷 연결이 필요합니다. 배경 제거 모델이 없거나 손상된 경우 다시 내려받을 수 있습니다. 현재 안내는 저장소의 소스 기준이며 이전 Windows ZIP과 기능이 다를 수 있습니다.

## 개발·검증

```powershell
.\setup.cmd
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe -B negative_raw_test.py
.\.venv\Scripts\python.exe -B zoom_detail_test.py
.\.venv\Scripts\python.exe app.py
```

나머지 합성 테스트는 PowerShell에서 다음 명령으로 실행합니다. 편집창 테스트는 Windows 데스크톱 세션이 필요합니다.

```powershell
Get-ChildItem -File -Filter '*_test.py' | ForEach-Object {
    & .\.venv\Scripts\python.exe -B $_.FullName
    if ($LASTEXITCODE -ne 0) { throw $_.Name }
}
```

- [상세 사용법 및 프리셋 출처](GUIDE.md)
- 버그를 제보할 때는 Windows 버전, 카메라 모델, RAW 압축 종류, 재현 순서를 알려주세요. 개인 사진이나 EXIF 원본은 붙이지 않아도 됩니다.
- FilmLab 소스는 [MIT](LICENSE)입니다. 의존성의 라이선스는 각각 적용됩니다. [외부 구성요소](THIRD_PARTY.md)
