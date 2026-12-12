"""합성 색상표와 야경으로 필름별 색 분리, 중간톤과 입자를 검증한다."""

from dataclasses import replace

import numpy as np

import engine
from film_stocks import apply_film_stock, build_film_stocks


def check_colors():
    # 검정부터 흰색까지의 회색과 실내등, 피부, 풀, 하늘을 흉내 낸 선형 RGB.
    chart = np.array([
        [0, 0, 0], [.045]*3, [.18]*3, [.6]*3, [1]*3,
        [.88, .48, .16], [.51, .28, .17], [.07, .29, .11], [.1, .21, .48],
    ], dtype=np.float32)
    source = np.tile(np.repeat(chart, 20, axis=0), (259, 1, 1))
    original = source.copy()
    recipes = build_film_stocks(engine.Settings)
    old = engine.PRESETS | engine.FUJI_RECIPES | engine.LEICA_LOOKS | engine.CLIPABAY_LOOKS
    assert len({s.look for s in recipes.values()}) == len(recipes) == 13
    assert not {s.look for s in old.values()} & {s.look for s in recipes.values()}
    for s in old.values():
        assert apply_film_stock(source, s.look) is source
    mist = recipes['Black Mist']
    assert replace(mist, look='None', bloom=0, bloom_radius=40, highlight_rolloff=0) == engine.Settings()
    assert apply_film_stock(source, mist.look) is source

    samples = {}
    for name, s in recipes.items():
        assert s.exposure == 0 and 0 <= s.grain <= 20
        result = engine.render(source, s)
        assert np.array_equal(result, engine.render(source, s)), name
        assert result.shape == source.shape and result.dtype == np.uint8
        # 입자 차이만으로 서로 다른 결과처럼 보이지 않게 색과 톤만 비교한다.
        plain = replace(s, grain=0, bloom=0, halation=0)
        flat = engine.render(source, plain)
        assert np.array_equal(flat[0], flat[-1]), name
        row = flat[0, 10::20].astype(np.int16)
        assert np.all(np.diff(row[:5].mean(axis=1)) > 0), name
        assert 107 < row[2].mean() < 132, name
        samples[s.look] = row
    assert np.array_equal(source, original)
    assert len({row.tobytes() for row in samples.values()}) == len(samples)
    for look in ('KodakTriX400', 'IlfordHP5Plus'):
        assert not np.ptp(samples[look], axis=1).any()
    assert samples['CineStill800T'][1, 2] > samples['CineStill800T'][1, 0] + 7
    assert samples['KodakColorPlus200'][2, 0] > samples['KodakColorPlus200'][2, 2]
    assert samples['KodakTriX400'][1, 0] < samples['IlfordHP5Plus'][1, 0]
    assert np.ptp(samples['FujiVelvia50'][7]) > np.ptp(samples['FujiPro400H'][7])
    assert np.ptp(samples['KodakEktar100'][8]) > np.ptp(samples['KodakPortra400'][8])


def check_lights():
    source = np.full((360, 600, 3), .004, np.float32)
    source[150:210, 270:330] = 1
    halos = []
    for name in ('CineStill 800T', 'CineStill 400D', 'CineStill 50D'):
        s = replace(engine.FILM_STOCKS[name], grain=0)
        image = engine.render(source, s)
        no_halo = engine.render(source, replace(s, halation=0))
        delta = image.astype(np.int16) - no_halo
        assert not delta[30, 30].any()
        edge = delta[180, 250:270]
        halos.append(int((edge[:, 0] - edge[:, 1]).max()))
    assert halos[0] > halos[1] > halos[2] >= 0, halos


def check_crop_and_lut():
    # 왼쪽 광원은 잘라낸 구도 밖에, 오른쪽 광원은 구도 안에 있다.
    source = np.full((300, 450, 3), .003, np.float32)
    source[100:200, :150] = 1
    source[130:180, 300:340] = 1
    stock = replace(engine.FILM_STOCKS['CineStill 800T'], crop_box=(1/3, .1, .9, .9))
    for settings in (stock, replace(stock, look='classic_bw')):
        preview = engine.render(source, settings)[30:270, 150:405]
        native = engine.render(source[30:270, 150:405], settings, aligned=True)
        np.testing.assert_array_equal(preview, native)
        # 흑백 LUT를 쓸 때도 사용자가 켠 붉은 번짐은 남는다.
        r, g, b = native[120, 149].astype(int)
        assert r > max(g, b) + 10, (r, g, b)


if __name__ == '__main__':
    check_colors()
    check_lights()
    check_crop_and_lut()
    print('통과 · 필름 12종과 Black Mist, 색 분리, 중간톤, 흑백, 시네스틸 광원 번짐, 기존 룩 보존')
