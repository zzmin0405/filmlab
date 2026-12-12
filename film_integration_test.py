"""합성 사진으로 필름 편집부터 실제 파일 출력까지 확인한다. python -B film_integration_test.py"""

from dataclasses import replace
from hashlib import sha256
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from unittest.mock import patch

import numpy as np
from PIL import Image, JpegImagePlugin


def make_source(path):
    y, x = np.ogrid[:1200, :1920]
    pixels = np.empty((1200, 1920, 3), dtype=np.uint8)
    pixels[..., 0] = 18 + x // 12
    pixels[..., 1] = 15 + y // 16
    pixels[..., 2] = 24 + (x + y) // 32
    pixels[350:620, 1240:1590] = (215, 210, 205)
    pixels[630:655, 880:905] = (230, 245, 255)
    Image.fromarray(pixels).save(path)


def wait_for(ui, ready):
    end = time.monotonic() + 60
    while time.monotonic() < end:
        ui.root.update()
        if ui.root.callback_errors:
            raise ui.root.callback_errors[0]
        if ready():
            return
        time.sleep(.01)
    raise AssertionError(ui.status.get())


def wait_preview(ui):
    wait_for(ui, lambda: ui.auto_job is None and ui.shown_rev == ui.rev and ui.shown_tier == 1)


def check_auto(ui, engine):
    def tones(settings):
        return {key: getattr(settings, key) for key in engine.AUTO_TONE_KEYS}

    ui.preset('Leica · Classic')
    classic = ui.settings()
    ui.auto_tone_button.invoke()
    wait_preview(ui)
    adjusted = ui.settings()
    chrome = engine.LEICA_LOOKS['Leica · Chrome']
    # 네 값 모두 두 룩의 기본값과 달라야 부분 초기화도 검출된다.
    for key, value in tones(adjusted).items():
        assert value not in (getattr(classic, key), getattr(chrome, key)), key
    ui.auto_tone_button.invoke()
    wait_preview(ui)
    assert ui.settings() == adjusted

    ui.preset('Leica · Chrome')
    assert ui.settings() == replace(chrome, auto_before=tones(chrome), **tones(adjusted))
    assert ui.auto_previous == tones(chrome)
    # 저장 후 다시 열어도 자동 보정 상태가 남고 같은 룩의 재계산은 누적되지 않는다.
    prior = ui.settings()
    saved = json.loads(json.dumps(ui.edits[str(ui.source)]))
    ui.apply(ui.restore_settings(saved))
    assert ui.settings() == prior
    assert ui.undo_auto_button.instate(['!disabled'])
    ui.vars['temp'].set(chrome.temp + 5)
    ui.changed('temp')
    ui.start_crop()
    ui.crop_choice.set('3:2')
    ui.crop_draft = (.05, .02, .95, .98)
    ui.accept_crop()
    wait_preview(ui)
    edited = ui.settings()
    assert edited.crop_ratio == '3:2' and edited.temp == chrome.temp + 5
    ui.auto_compare_button.invoke()
    wait_preview(ui)
    assert ui.auto_preview and ui.settings() == edited
    before_auto = ui.after.copy()
    ui.undo_auto_button.invoke()
    wait_preview(ui)
    assert not ui.auto_preview and ui.auto_previous is None
    reverted = replace(edited, auto_before=None, **tones(chrome))
    assert ui.settings() == reverted
    assert np.array_equal(ui.after, before_auto)
    ui.undo_edit()
    assert ui.settings() == edited and ui.auto_previous == tones(chrome)
    ui.redo_edit()
    assert ui.settings() == reverted and ui.auto_previous is None


def check_film(ui, engine):
    name = next(key for key in engine.FILM_STOCKS if '800T' in key)
    stock = engine.FILM_STOCKS[name]
    ui.editor_mode.set('필름')
    ui.switch_editor()
    assert name in ui.stock_combo['values']
    # 미리보기 생성 도중 닫아도 파괴된 창의 콜백이 예약되어 있지 않아야 한다.
    before = set(ui.root.tk.call('after', 'info'))
    ui.gallery_button.invoke()
    gallery = ui.stock_gallery
    gallery.withdraw()
    close, = [b for frame in gallery.winfo_children() for b in frame.winfo_children()
              if b.winfo_class() == 'TButton' and b['text'] == '닫기']
    close.invoke()
    assert ui.stock_gallery is None
    assert not set(ui.root.tk.call('after', 'info')) - before
    ui.gallery_button.invoke()
    gallery = ui.stock_gallery
    gallery.withdraw()
    cards = {button['text'].splitlines()[0]: button for frame in gallery.winfo_children()
             for button in frame.winfo_children() if isinstance(button, tk.Button)}
    assert set(cards) == set(ui.stock_combo['values'])
    wait_for(ui, lambda: all(card['image'] for card in cards.values()))
    cards[name].invoke()
    assert ui.stock_gallery is None
    assert ui.stock.get() == name and ui.settings().look == stock.look and ui.settings().crop_ratio == '3:2'
    original = ui.settings()
    ui.stock_combo.event_generate('<MouseWheel>', delta=-120)
    ui.root.update()
    assert ui.settings() == original
    ui.editor_mode.set('효과')
    ui.switch_editor()
    mist = engine.FILM_STOCKS['Black Mist']
    ui.mist_button.invoke()
    assert ui.settings() == replace(original, bloom=mist.bloom, bloom_radius=mist.bloom_radius,
                                    highlight_rolloff=mist.highlight_rolloff)
    effects = ('halation', 'bloom', 'highlight_rolloff', 'halation_radius',
               'halation_hue', 'halation_threshold', 'bloom_radius')
    defaults = engine.Settings()
    ui.reset_effects_button.invoke()
    assert ui.settings() == replace(original, **{k: getattr(defaults, k) for k in effects})
    ui.undo_edit()
    assert ui.settings().bloom == mist.bloom
    ui.redo_edit()
    assert ui.settings().bloom == 0
    ui.stock_combo.event_generate('<<ComboboxSelected>>')
    for key in effects:
        value = getattr(stock, key)
        assert ui.vars[key].get() == value
        ui.vars[key].set(value + 1)
        ui.changed(key)
        assert getattr(ui.settings(), key) == value + 1, key
    wait_preview(ui)
    current = ui.settings()
    assert ui.restore_settings(json.loads(json.dumps(ui.edits[str(ui.source)]))) == current
    pixels = np.asarray(ui.display_photo(ui.after))
    ui.start_crop()
    wait_preview(ui)
    ui.cancel_crop()
    wait_preview(ui)
    assert ui.settings() == current
    np.testing.assert_array_equal(ui.display_photo(ui.after), pixels)


def check_zoom(ui):
    canvas = ui.canvas
    photo = ui.display_photo(ui.after)
    width, height = canvas.winfo_width(), canvas.winfo_height()
    assert ui.zoom == 1 and ui.zoom_text.get() == '100% 맞춤'
    assert ui.after.width <= 1700 and photo.width < 1728
    pane = ui.active_pane(width // 2)
    fit = ui.viewport(photo, *pane)
    assert fit[0] == min((width - 16) / photo.width, (height - 16) / photo.height) < 1
    x, y = round(width * .58), round(height * .54)
    # 가로세로 모두 캔버스보다 커져서 두 축이 움직일 수 있는 상태에서 고정점을 검사한다.
    for _ in range(4):
        canvas.event_generate('<MouseWheel>', x=x, y=y, delta=120)
    previous = ui.viewport(photo, *pane)
    canvas.event_generate('<MouseWheel>', x=x, y=y, delta=120)
    zoomed = ui.viewport(photo, *pane)
    assert ui.zoom > 2
    for coord, index in ((x, 7), (y, 8)):
        assert abs((coord - previous[index]) / previous[0] - (coord - zoomed[index]) / zoomed[0]) < 3
    pan = ui.pan
    canvas.event_generate('<ButtonPress-1>', x=x, y=y)
    canvas.event_generate('<Motion>', x=x + 30, y=y + 25, state=256)
    canvas.event_generate('<ButtonRelease-1>', x=x + 30, y=y + 25)
    assert pan != ui.pan
    canvas.event_generate('<MouseWheel>', x=x, y=y, delta=-1200)
    assert ui.zoom == 1 and ui.pan == (.5, .5)

    ui.native_button.invoke()
    wait_for(ui, lambda: ui.native_job is None)
    assert ui.native_image is not None, ui.status.get()
    assert ui.zoom_text.get() == '1:1 실제 픽셀'
    assert ui.native_image.size == (1728, 1152)
    left, top, right, bottom = ui.native_box(width, height)
    shown = ui.display_images[0]
    assert (shown.width(), shown.height()) == (right - left, bottom - top)
    pixel = ui.root.tk.call(str(shown), 'get', 30, 40)
    assert tuple(pixel) == ui.native_image.getpixel((left + 30, top + 40))
    ui.pan_native(20, 15)
    assert ui.native_pan == (left + 20, top + 15)
    return ui.native_image


def check_export(ui, app, directory, native):
    def save(mode, folder, quality=None):
        destination = directory / folder
        dialog = ui.export_current()
        dialog.withdraw()
        dialog.mode.set(next(name for name, value in app.EXPORT_MODES.items() if value[0] == mode))
        dialog.change_mode()
        dialog.path.set(str(destination))
        if quality:
            dialog.resize.set('정확한 가로 × 세로로 자르기')
            dialog.out_width.set('720')
            dialog.out_height.set('480')
            dialog.quality.set(str(quality))
        if mode == 'DCWebP':
            dialog.lossless.set(True)
        dialog.commit()
        wait_for(ui, lambda: ui.export_job is None)
        output, = destination.iterdir()
        return output

    # 1:1에서 잘려 보이는 영역과 무관하게 편집한 사진 전체를 내보낸다.
    with Image.open(save('DCWebP', 'dc')) as image:
        assert image.format == 'WEBP' and image.info['icc_profile']
        assert np.array_equal(image, native)
    ui.escape_native()
    assert ui.native_image is None and ui.zoom == 1
    assert ui.zoom_text.get() == '100% 맞춤'
    with Image.open(save('IG1080', 'ig')) as image:
        assert image.format == 'JPEG' and image.size == (1080, 720)
        assert image.info['icc_profile'] and JpegImagePlugin.get_sampling(image) == 0
    with Image.open(save('Original', 'low', 75)) as low, Image.open(save('Original', 'high', 95)) as high:
        assert low.size == high.size == (720, 480)
        assert sum(high.quantization[0]) < sum(low.quantization[0])


def run(directory):
    # 앱 초기화 시 기존 편집 기록을 읽지 않는다.
    import engine
    import app
    if app.STATE.resolve() != directory / 'FilmLab' / 'edits.json':
        raise AssertionError('임시 편집 기록 경로가 아니므로 중단합니다.')
    source = directory / 'synthetic.png'
    make_source(source)
    original = sha256(source.read_bytes()).digest()
    root = tk.Tk()
    root.attributes('-alpha', 0)
    root.callback_errors = []
    root.report_callback_exception = lambda kind, exc, tb: root.callback_errors.append(exc.with_traceback(tb))
    with patch.object(app, 'messagebox') as messages:
        ui = app.App(root)
        try:
            root.update()
            ui.set_folder(directory, source)
            wait_preview(ui)
            check_auto(ui, engine)
            check_film(ui, engine)
            native = check_zoom(ui)
            check_export(ui, app, directory, native)
        finally:
            ui.close()
        assert not messages.mock_calls, messages.mock_calls
    assert app.STATE.is_file() and sha256(source.read_bytes()).digest() == original
    print('통과 · 자동 톤 유지 및 취소, 필름 조절, 화면 맞춤과 1:1, JPEG·WebP 출력, 원본 보존')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-test-') as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        run(Path(folder).resolve())
