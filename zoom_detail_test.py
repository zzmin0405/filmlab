"""휠 확대와 실제 픽셀 보기에서 고해상도 갱신을 검사한다. python -B zoom_detail_test.py"""

from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import ImageTk

from cull_integration_test import editor, open_folder
from film_integration_test import make_source, wait_for, wait_preview
from negative_raw_test import HEIGHT, WIDTH, make_raw


def canvas_pixels(ui, index=0):
    return np.asarray(ImageTk.getimage(ui.display_images[index]).convert('RGB'))


def wheel_detail(ui):
    c = ui.canvas
    w, h = c.winfo_width(), c.winfo_height()
    assert ui.zoom == 1 and max(ui.after.size) <= 1700
    for _ in range(6):
        c.event_generate('<MouseWheel>', x=round(w*.54), y=round(h*.52), delta=120)
    assert ui.zoom > 2 and ui.native_image is None
    zoom, pan = ui.zoom, ui.pan
    wait_for(ui, lambda: ui.detail_image is not None and ui.detail_rev == ui.rev)
    assert ui.zoom == zoom and ui.pan == pan and ui.native_image is None
    assert max(ui.after.size) <= 1700 and ui.detail_image.width > ui.after.width
    expected, _, _ = ui.view_pixels(ui.detail_image, 0, w, h)
    np.testing.assert_array_equal(canvas_pixels(ui), expected)


def wait_native(ui):
    wait_for(ui, lambda: ui.native_image is not None and ui.native_request is None and ui.native_job is None)
    assert ui.zoom_text.get() == '1:1 실제 픽셀'


def check_native(ui, expected, pan):
    wait_preview(ui)
    wait_native(ui)
    assert ui.native_pan == pan
    np.testing.assert_array_equal(ui.native_image, expected)
    box = ui.native_box(ui.canvas.winfo_width(), ui.canvas.winfo_height())
    assert box[:2] == pan
    np.testing.assert_array_equal(canvas_pixels(ui), expected.crop(box))


def check_live_edit(ui):
    cached = ui.detail_image
    ui.native_button.invoke()
    assert ui.native_image is cached and ui.native_job is None
    wait_native(ui)
    assert ui.native_image.size == (WIDTH, HEIGHT)
    before = ui.native_image.copy()
    c = ui.canvas
    x, y = c.winfo_width()//2, c.winfo_height()//2
    left, top = ui.native_pan
    c.event_generate('<ButtonPress-1>', x=x, y=y)
    c.event_generate('<Motion>', x=x-31, y=y-19, state=256)
    c.event_generate('<ButtonRelease-1>', x=x-31, y=y-19)
    pan = left + 31, top + 19
    check_native(ui, before, pan)

    # 연속 입력 도중에는 현재 1:1 화면을 유지하고 마지막 보정값으로 갱신한다.
    for value in (.15, .35, .65):
        rev = ui.rev
        ui.sliders['exposure'].set(value)
        ui.root.update_idletasks()
        assert ui.rev > rev and ui.settings().exposure == value
        assert ui.native_image is not None and ui.native_pan == pan
    after = ui.render_native(ui.source, ui.settings())
    assert not np.array_equal(before, after)
    check_native(ui, after, pan)
    ui.undo_edit()
    assert ui.native_image is not None and ui.settings().exposure == 0
    check_native(ui, before, pan)
    ui.redo_edit()
    assert ui.native_image is not None and ui.settings().exposure == .65
    check_native(ui, after, pan)

    c.event_generate('<Escape>')
    ui.root.update()
    assert ui.native_image is None and ui.native_request is None
    ui.native_button.invoke()
    wait_native(ui)
    # 슬라이더를 직접 누르면 캔버스에서 포커스가 빠져도 Esc로 닫을 수 있어야 한다.
    slider = ui.sliders['exposure']
    x, y = slider.coords(-.75)
    slider.event_generate('<ButtonPress-1>', x=x, y=y)
    slider.event_generate('<ButtonRelease-1>', x=x, y=y)
    ui.root.update()
    wait_native(ui)
    assert ui.settings().exposure < 0 and ui.root.focus_get() == slider
    slider.event_generate('<Escape>')
    ui.root.update()
    assert ui.native_image is None and ui.native_request is None
    ui.native_button.invoke()
    wait_native(ui)
    ui.reset_zoom()
    assert ui.native_image is None and ui.native_request is None
    assert ui.zoom == 1 and ui.pan == (.5, .5) and ui.zoom_text.get() == '100% 맞춤'


def check_stale_render(ui, other):
    """이전 사진의 현상을 다른 사진으로 이동한 뒤에 완료시킨다."""
    ui.native_button.invoke()
    wait_native(ui)
    started, release = Event(), Event()
    submit = ui.native_pool.submit
    tasks = []

    def delayed_submit(fn, *args, **kwargs):
        def run():
            started.set()
            if not release.wait(20):
                raise AssertionError('테스트가 고해상도 작업을 재개하지 못했습니다.')
            return fn(*args, **kwargs)

        task = submit(run)
        tasks.append(task)
        return task

    try:
        with patch.object(ui.native_pool, 'submit', side_effect=delayed_submit):
            ui.vars['exposure'].set(-.5)
            ui.changed('exposure')
            wait_for(ui, started.is_set)
            assert ui.native_image is not None
            ui.go_to_photo(other)
            assert ui.native_image is None
    finally:
        release.set()
    wait_for(ui, lambda: all(task.done() for task in tasks) and ui.native_job is None)
    wait_preview(ui)
    assert ui.source == other and ui.settings().exposure == 0
    assert ui.native_image is None and ui.native_request is None and ui.detail_image is None
    wheel_detail(ui)
    assert ui.detail_image.size == (1920, 1200)


def check_comparison(ui):
    """같은 사진의 고해상도 기본 현상과 보정 결과를 캔버스 각 영역에서 대조한다."""
    c = ui.canvas
    w, h = c.winfo_width(), c.winfo_height()
    original = ui.detail_image.copy()

    def check_wipe(adjusted):
        left, x, y = ui.view_pixels(original, 0, w, h)
        right, rx, ry = ui.view_pixels(adjusted, 0, w, h)
        assert left.size == right.size and (x, y) == (rx, ry)
        cut = round(w * ui.wipe_ratio) - x
        assert 0 < cut < left.width
        shown = canvas_pixels(ui)[y:y+left.height, x:x+left.width]
        np.testing.assert_array_equal(shown[:, :cut], np.asarray(left)[:, :cut])
        np.testing.assert_array_equal(shown[:, cut:], np.asarray(right)[:, cut:])

    for mode, exposure in (('after', .45), ('before', .9), ('split', -.5), ('wipe', .75)):
        ui.view.set(mode)
        ui.select_view()
        ui.sliders['exposure'].set(exposure)
        ui.root.update_idletasks()
        assert ui.settings().exposure == exposure
        wait_preview(ui)
        wait_for(ui, lambda: ui.detail_rev == ui.rev
                 and (mode == 'after' or ui.detail_before is not None)
                 and (mode == 'before' or ui.detail_image is not None))
        assert ui.native_image is None and ui.after.width <= 1700
        if mode != 'after':
            np.testing.assert_array_equal(ui.detail_before, original)
        if mode != 'before':
            adjusted = ui.render_native(ui.source, ui.settings())
            np.testing.assert_array_equal(ui.detail_image, adjusted)
            assert not np.array_equal(original, adjusted)
        if mode in ('before', 'after'):
            photo = original if mode == 'before' else adjusted
            np.testing.assert_array_equal(canvas_pixels(ui), ui.view_pixels(photo, 0, w, h)[0])
        elif mode == 'split':
            assert len(ui.display_images) == 2
            np.testing.assert_array_equal(canvas_pixels(ui, 0), ui.view_pixels(original, 0, w//2, h)[0])
            np.testing.assert_array_equal(canvas_pixels(ui, 1), ui.view_pixels(adjusted, w//2, w-w//2, h)[0])
        else:
            check_wipe(adjusted)
            c.event_generate('<ButtonPress-1>', x=round(ui.wipe_ratio*w), y=h//2)
            c.event_generate('<Motion>', x=w*2//3, y=h//2, state=256)
            c.event_generate('<ButtonRelease-1>', x=w*2//3, y=h//2)
            assert abs(ui.wipe_ratio - 2/3) < .01
            check_wipe(adjusted)


def check_large_fit(ui):
    ui.view.set('after')
    ui.select_view()
    ui.reset_zoom()
    ui.root.maxsize(3200, 2200)
    ui.root.geometry('2350x1440+0+0')
    ui.root.update()
    w, h = ui.canvas.winfo_width(), ui.canvas.winfo_height()
    assert w > 1700 and ui.after.width == 1700
    wait_for(ui, lambda: ui.detail_rev == ui.rev and ui.detail_image is not None)
    assert ui.zoom == 1 and ui.zoom_text.get() == '100% 맞춤'
    assert ui.screen_photo().size == (1920, 1200)
    assert ui.native_image is None
    expected = ui.view_pixels(ui.render_native(ui.source, ui.settings()), 0, w, h)[0]
    np.testing.assert_array_equal(canvas_pixels(ui), expected)
    ui.root.geometry('1180x760+0+0')
    ui.root.update()
    ui.start_crop()
    ui.crop_draft = (.30, .30, .70, .70)
    ui.accept_crop()
    wait_preview(ui)
    wait_for(ui, lambda: ui.detail_rev == ui.rev and ui.detail_image is not None)
    assert ui.screen_photo().size == (768, 480)
    np.testing.assert_array_equal(ui.screen_photo(), ui.render_native(ui.source, ui.settings()))


def run(directory):
    import app
    if app.STATE.resolve() != directory / 'FilmLab' / 'edits.json':
        raise AssertionError('임시 편집 기록 경로가 아니므로 중단합니다.')
    raw = make_raw(directory / 'A.dng')
    other = directory / 'B.png'
    make_source(other)
    originals = {path: sha256(path.read_bytes()).digest() for path in (raw, other)}
    with editor(app) as ui:
        open_folder(ui, raw)
        assert ui.after.size == (WIDTH//2, HEIGHT//2)
        wheel_detail(ui)
        check_live_edit(ui)
        check_stale_render(ui, other)
        check_comparison(ui)
        check_large_fit(ui)
    assert all(sha256(path.read_bytes()).digest() == digest for path, digest in originals.items())
    print('통과 · 휠 확대 자동 고화질, 1:1 편집·이력, Esc·맞춤, 사진 전환, 비교 화면, 큰 창과 크롭')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-zoom-') as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        run(Path(folder).resolve())
