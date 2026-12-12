"""선별·필터·사진별 일괄 출력을 검사한다. python -B cull_integration_test.py"""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import tkinter as tk
from unittest.mock import patch

import numpy as np
from PIL import Image

from film_integration_test import wait_for, wait_preview


def make_photos(directory):
    first, other = directory / '사진', directory / '다른 폴더'
    first.mkdir()
    other.mkdir()
    paths = first/'A.png', first/'B.jpg', first/'C.png', first/'D.jpg', other/'B.jpg'
    y, x = np.ogrid[:640, :960]
    pixels = np.empty((640, 960, 3), np.uint8)
    pixels[..., 0] = 30 + x // 5
    pixels[..., 1] = 10 + y // 3
    for index, path in enumerate(paths):
        pixels[..., 2] = (x // 6 + y // 8 + index * 40) % 256
        Image.fromarray(pixels).save(path)
    return paths


@contextmanager
def editor(app):
    root = tk.Tk()
    root.attributes('-alpha', 0)
    root.callback_errors = []
    root.report_callback_exception = lambda kind, exc, tb: root.callback_errors.append(exc.with_traceback(tb))
    with patch.object(app, 'messagebox') as messages:
        ui = app.App(root)
        try:
            root.update()
            yield ui
        finally:
            # 같은 프로세스에서 다시 열 때 이전 Tk 창의 타이머가 남지 않게 한다.
            for timer in root.tk.call('after', 'info'):
                root.after_cancel(timer)
            ui.close()
        assert not root.callback_errors, root.callback_errors
        assert not messages.mock_calls, messages.mock_calls


def open_folder(ui, target):
    ui.set_folder(target.parent, target)
    wait_preview(ui)
    assert ui.source == target


def edit(ui, path, look, exposure, ratio, crop):
    ui.go_to_photo(path)
    wait_preview(ui)
    assert ui.source == path
    ui.preset(look)
    ui.vars['exposure'].set(exposure)
    ui.changed('exposure')
    ui.start_crop()
    ui.crop_choice.set(ratio)
    ui.crop_draft = crop
    ui.accept_crop()
    wait_preview(ui)
    settings = ui.settings()
    assert settings.exposure == exposure and settings.crop_box == crop and settings.crop_ratio == ratio
    return settings


def check_filter(ui, name, visible):
    ui.list_filter.set(name)
    ui.filter_list()
    ui.root.update()
    rows = [ui.list.item(row, 'text') for row in ui.list.get_children()]
    assert len(rows) == len(visible), (name, rows)
    assert all(any(path.name in row for row in rows) for path in visible), (name, rows)


def check_export(ui, directory, expected):
    import engine

    active, settings = ui.source, ui.settings()
    assert set(ui.picked_paths()) == set(expected)
    dialog = ui.export_picks()
    dialog.withdraw()
    assert len(dialog.srcs) == len(expected) and set(dialog.srcs) == set(expected)
    assert dialog.policy.get() == 'individual' and dict(dialog.items) == expected
    if len(expected) == 1:
        assert active not in expected and dialog.dims == (384, 480)
        import app
        old = next(iter(expected.values()))
        dialog.policy.set('tone')
        dialog.change_policy()
        assert dialog.dims == (384, 480)
        assert dialog.items[0][1] == replace(old, **{k: getattr(settings, k) for k in app.LOOK_COPY_KEYS})
        dialog.policy.set('shared')
        dialog.change_policy()
        assert dialog.items[0][1] == replace(settings, crop_box=(0, 0, 1, 1), crop_ratio='Free')
        dialog.policy.set('individual')
        dialog.change_policy()
        assert dict(dialog.items) == expected
    output, reference = directory/'출력', directory/'단일'
    dialog.path.set(str(output))
    options = dialog.options()
    dialog.commit()
    wait_for(ui, lambda: ui.export_job is None)
    assert ui.source == active and ui.settings() == settings

    # 크롭 크기와 색감 모두 사진마다 따로 내보낸 결과와 일치해야 한다.
    for path, saved in expected.items():
        engine.export_one(path, engine.output_name(path, reference, options), saved, options)
    assert {path.name for path in output.iterdir()} == {path.name for path in reference.iterdir()}
    for path in reference.iterdir():
        with Image.open(path) as single, Image.open(output/path.name) as batch:
            assert batch.size == single.size and batch.format == single.format
            np.testing.assert_array_equal(batch, single)


def check_sync(ui, app, a, b, d, saved_a, saved_b):
    """B의 색감만 A에 복사하고, 이후 직접 편집한 사진은 되돌리기에서 보호한다."""
    ui.go_to_photo(b)
    wait_preview(ui)
    assert ui.settings() == saved_b
    with patch.object(app.messagebox, 'askyesno', return_value=False) as confirm:
        ui.sync_picks()
        confirm.assert_called_once()
        assert not ui.sync_history and ui.restore_settings(ui.edits[str(a)]) == saved_a
        confirm.return_value = True
        ui.sync_picks()
    assert ui.settings() == saved_b and set(ui.sync_history) == {a}
    ui.go_to_photo(a)
    wait_preview(ui)
    synced = ui.settings()
    assert synced == replace(saved_a, **{key: getattr(saved_b, key) for key in app.LOOK_COPY_KEYS})
    assert synced.look == saved_b.look and synced.exposure == saved_a.exposure
    assert synced.rotation == saved_a.rotation and synced.crop_box == saved_a.crop_box
    ui.undo_sync()
    wait_preview(ui)
    assert ui.settings() == saved_a and not ui.sync_history

    ui.go_to_photo(b)
    wait_preview(ui)
    ui.set_flags([d], 'pick')
    with patch.object(app.messagebox, 'askyesno', return_value=True):
        ui.sync_picks()
    assert set(ui.sync_history) == {a, d}
    ui.go_to_photo(d)
    wait_preview(ui)
    ui.vars['exposure'].set(.55)
    ui.changed('exposure')
    edited = ui.settings()
    ui.undo_sync()
    assert not ui.sync_history and ui.settings() == edited
    assert ui.restore_settings(ui.edits[str(d)]) == edited
    assert ui.restore_settings(ui.edits[str(a)]) == saved_a
    ui.set_flags([d], '')


def check_marking_and_retry(ui, app, directory, a, b, c, d):
    import engine

    ui.go_to_photo(a)
    wait_preview(ui)
    ui.browser.advance.set(True)
    ui.browser.mark_buttons[0].invoke()
    assert ui.source == b and ui.picked_paths() == [a]
    ui.browser.advance.set(False)
    ui.browser.mark_buttons[1].invoke()
    assert ui.flags[b] == 'reject'
    ui.browser.mark_buttons[2].invoke()
    ui.flush()
    assert not app.STATE.exists(), '선별만으로는 보정 기록을 만들지 않는다.'
    check_filter(ui, '미분류', [b, c, d])
    ui.set_flags([b], 'pick')
    assert ui.source == c and ui.browser.visible == [2, 3]
    ui.set_flags([b], '')
    assert ui.browser.visible == [1, 2, 3]
    check_filter(ui, '전체', [a, b, c, d])
    wait_preview(ui)
    gallery = ui.open_gallery()
    gallery.withdraw()
    gallery.toggle(1)
    gallery.toggle(3, extend=True)
    assert ui.picked_paths() == [a, b, c, d]
    gallery.export()
    dialog = ui.export_dialog
    dialog.withdraw()
    assert dialog.srcs == [a, b, c, d]
    output = directory / '중지와 재시작'
    dialog.path.set(str(output))
    started, finish = Event(), Event()
    real_export = engine.export_one

    def pause_first(*args):
        started.set()
        assert finish.wait(8)
        return real_export(*args)

    with patch.object(engine, 'export_one', side_effect=pause_first):
        dialog.commit()
        try:
            wait_for(ui, lambda: started.is_set() and ui.batch_progress.get().startswith('1 /'))
            ui.cancel_button.invoke()
            assert ui.export_cancel.is_set()
        finally:
            finish.set()
        wait_for(ui, lambda: ui.export_job is None)
    assert len(list(output.iterdir())) == 1
    remaining = ui.retry_batch[0]
    assert [p for p, _ in remaining] == [b, c, d]
    ui.set_flags([a, b, c, d], '')
    ui.retry_button.invoke()
    wait_for(ui, lambda: ui.export_job is None)
    assert len(list(output.iterdir())) == 4 and ui.retry_batch is None
    assert not ui.picked_paths()


def check_broken_first(ui, app, directory, photo):
    folder = directory / '손상 파일 포함'
    folder.mkdir()
    broken, good = folder/'A.dng', folder/'B.jpg'
    broken.write_bytes(b'not a raw file')
    good.write_bytes(photo.read_bytes())
    open_folder(ui, good)
    ui.set_flags([broken, good], 'pick')
    dialog = ui.export_picks()
    dialog.withdraw()
    assert dialog.dims is None and dialog.srcs[0] == broken
    dialog.path.set(str(folder/'결과'))
    with patch.object(app.messagebox, 'showwarning') as warning:
        dialog.commit()
        wait_for(ui, lambda: ui.export_job is None)
        assert warning.call_count == 1 and broken.name in warning.call_args.args[1]
    assert len(list((folder/'결과').glob('B-*.jpg'))) == 1
    assert [p for p, _ in ui.retry_batch[0]] == [broken]


def run(directory):
    # 앱이 시작하면서 개인 편집 기록을 읽지 않게 한다.
    import app
    if app.STATE.resolve() != directory / 'FilmLab' / 'edits.json':
        raise AssertionError('임시 편집 기록 경로가 아니므로 중단합니다.')
    a, b, c, d, other = make_photos(directory)
    originals = {p: sha256(p.read_bytes()).digest() for p in (a, b, c, d, other)}
    with editor(app) as ui:
        open_folder(ui, a)
        assert not ui.picked_paths()
        check_marking_and_retry(ui, app, directory, a, b, c, d)
        saved_b = edit(ui, b, 'Leica · Chrome', -.45, '4:5', (.30, .125, .70, .875))
        ui.go_to_photo(a)
        wait_preview(ui)
        ui.set_rotation(2.5)
        saved_a = edit(ui, a, 'Leica · Classic', .65, '1:1', (.20, .05, .80, .95))
        assert saved_a.rotation == 2.5
        ui.set_flags([c, d], 'reject')
        ui.set_flags([d], '')
        ui.set_flags([b], 'pick')
        assert ui.source == a and ui.settings() == saved_a
        assert ui.flags.get(c) == 'reject' and ui.flags.get(d, '') == ''
        check_export(ui, directory/'한 장', {b: saved_b})

        ui.set_flags([a, b], 'pick')
        for name, paths in [('선택', [a, b]), ('제외', [c]), ('미분류', [d]), ('전체', [a, b, c, d])]:
            check_filter(ui, name, paths)
            assert set(ui.picked_paths()) == {a, b}
        ui.go_to_photo(a)
        wait_preview(ui)
        assert ui.settings() == saved_a
        check_export(ui, directory/'여러 장', {a: saved_a, b: saved_b})
        check_sync(ui, app, a, b, d, saved_a, saved_b)

        open_folder(ui, other)
        assert not ui.picked_paths() and ui.flags.get(other, '') == ''
        ui.set_flags([other], 'reject')
        open_folder(ui, b)
        assert ui.settings() == saved_b and set(ui.picked_paths()) == {a, b}
        ui.flush()
        assert app.STATE.is_file() and app.STATE.with_name('flags.json').is_file()

    # 디스크에서 편집과 선별을 복구하고 다른 폴더의 동명 사진과 구분한다.
    with editor(app) as ui:
        open_folder(ui, a)
        assert ui.settings() == saved_a and set(ui.picked_paths()) == {a, b}
        assert ui.flags.get(c) == 'reject' and ui.flags.get(d, '') == ''
        ui.go_to_photo(b)
        wait_preview(ui)
        assert ui.settings() == saved_b
        open_folder(ui, other)
        assert ui.flags.get(other) == 'reject' and not ui.picked_paths()
        check_filter(ui, '선택', [])
        check_broken_first(ui, app, directory, other)
    assert all(sha256(p.read_bytes()).digest() == digest for p, digest in originals.items())
    print('통과 · 선별과 필터, 동명 사진 구분, 재시작, 단일·일괄 출력 픽셀, 색감 복사와 되돌리기, 원본 보존')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-cull-') as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        run(Path(folder).resolve())
