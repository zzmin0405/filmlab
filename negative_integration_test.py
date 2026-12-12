"""합성 베이어 DNG로 필름 자동 현상을 확인한다. python -B negative_integration_test.py"""

from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image

from cull_integration_test import editor, open_folder
from film_integration_test import wait_for, wait_preview
from negative_raw_test import HEIGHT, WIDTH, make_raw


def pixels(ui):
    wait_preview(ui)
    return np.array(ui.display_photo(ui.after))


def check_buttons(ui, engine):
    modes = engine.NEGATIVE_LOOKS
    assert len(modes) == 4 and set(ui.negative_buttons) == set(modes)
    base, original = ui.settings(), pixels(ui)
    assert base.look == engine.Settings().look and ui.after.size == (WIDTH//2, HEIGHT//2)
    previous = base
    seen = set()
    for name, recipe in modes.items():
        button = ui.negative_buttons[name]
        button.invoke()
        first, active = pixels(ui), ui.settings()
        assert active.look == recipe.look and not np.array_equal(first, original), name
        assert button.instate(['selected']) and ui.negative_off.instate(['!disabled'])
        seen.add(sha256(first.tobytes()).digest())
        button.invoke()
        np.testing.assert_array_equal(pixels(ui), first)
        assert ui.settings() == active
        ui.undo_edit()
        assert ui.settings() == previous
        ui.redo_edit()
        np.testing.assert_array_equal(pixels(ui), first)
        assert ui.settings() == active
        previous = active
    assert len(seen) == len(modes)
    ui.preset('기본 현상')
    np.testing.assert_array_equal(pixels(ui), original)
    assert ui.settings() == base


def check_edits(ui, engine):
    names = list(engine.NEGATIVE_LOOKS)
    ui.lens_auto.set(False)
    ui.lens_changed()
    for key, value in (('exposure', -.65), ('temp', 12), ('tint', -3)):
        ui.vars[key].set(value)
        ui.changed(key)
    ui.start_crop()
    ui.crop_choice.set('3:2')
    ui.crop_draft = (.125, .125, .875, .875)
    ui.accept_crop()
    wait_preview(ui)
    manual = ui.settings()
    assert manual.exposure == -.65 and not manual.lens_auto and manual.crop_ratio == '3:2'

    ui.develop_negative(names[0])
    wait_preview(ui)
    first = ui.settings()
    assert first.look == engine.NEGATIVE_LOOKS[names[0]].look
    assert first.exposure == manual.exposure
    assert (first.temp, first.tint) == (12, -3)
    assert (first.crop_box, first.crop_ratio, first.lens_auto) == (manual.crop_box, '3:2', False)
    ui.auto_tone_button.invoke()
    wait_preview(ui)
    auto = ui.settings()
    assert auto.auto_before and auto.auto_before['exposure'] == manual.exposure
    ui.negative_buttons[names[1]].invoke()
    result = pixels(ui)
    changed = ui.settings()
    assert changed.look == engine.NEGATIVE_LOOKS[names[1]].look and changed.auto_before
    for key in (*engine.AUTO_TONE_KEYS, 'temp', 'tint', 'crop_box', 'crop_ratio', 'lens_auto'):
        assert getattr(changed, key) == getattr(auto, key), key
    ui.negative_buttons[names[1]].invoke()
    np.testing.assert_array_equal(pixels(ui), result)
    assert ui.settings() == changed
    ui.negative_off.invoke()
    wait_preview(ui)
    assert ui.negative_off.instate(['disabled'])
    assert ui.settings() == replace(manual, auto_before=auto.auto_before,
                                    **{k: getattr(auto, k) for k in engine.AUTO_TONE_KEYS})
    ui.undo_edit()
    np.testing.assert_array_equal(pixels(ui), result)
    ui.undo_auto_button.invoke()
    wait_preview(ui)
    assert ui.settings() == replace(changed, auto_before=None, **auto.auto_before)
    ui.undo_edit()
    np.testing.assert_array_equal(pixels(ui), result)
    assert ui.settings() == changed
    return changed, result


def check_sync(ui, app, source, second, developed):
    ui.go_to_photo(second)
    wait_preview(ui)
    ui.vars['exposure'].set(1.2)
    ui.changed('exposure')
    ui.vars['temp'].set(-15)
    ui.changed('temp')
    original = pixels(ui)
    target = ui.settings()
    assert target.exposure != developed.exposure
    ui.set_flags([second], 'pick')
    ui.go_to_photo(source)
    wait_preview(ui)
    assert ui.settings() == developed
    assert ui.negative_picks_button.winfo_ismapped()
    with patch.object(app.messagebox, 'askyesno', return_value=True) as confirm:
        ui.negative_picks_button.invoke()
        confirm.assert_called_once()
    expected = replace(target, **{key: getattr(developed, key) for key in app.NEGATIVE_KEYS})
    assert ui.restore_settings(ui.edits[str(second)]) == expected
    assert expected.temp != developed.temp and expected.temp == target.temp
    ui.undo_sync()
    assert ui.restore_settings(ui.edits[str(second)]) == target
    with patch.object(app.messagebox, 'askyesno', return_value=True) as confirm:
        ui.sync_picks()
        confirm.assert_called_once()
    assert ui.settings() == developed
    ui.go_to_photo(second)
    assert not np.array_equal(pixels(ui), original)
    copied = ui.settings()
    assert copied.look == developed.look and copied.exposure == target.exposure
    assert copied.crop_box == target.crop_box and copied.lens_auto == target.lens_auto
    assert copied.auto_before == target.auto_before
    return copied


def check_export(ui, app, destination):
    ui.native_button.invoke()
    wait_for(ui, lambda: ui.native_job is None)
    assert ui.native_image is not None and ui.native_image.size == (WIDTH*3//4, HEIGHT*3//4)
    native = np.array(ui.native_image)
    dialog = ui.export_current()
    dialog.withdraw()
    dialog.mode.set(next(name for name, value in app.EXPORT_MODES.items() if value[0] == 'DCWebP'))
    dialog.change_mode()
    dialog.lossless.set(True)
    dialog.path.set(str(destination))
    dialog.commit()
    wait_for(ui, lambda: ui.export_job is None)
    output, = destination.iterdir()
    with Image.open(output) as exported:
        assert exported.format == 'WEBP' and exported.info['icc_profile']
        np.testing.assert_array_equal(exported, native)


def run(directory):
    import app
    import engine
    if app.STATE.resolve() != directory / 'FilmLab' / 'edits.json':
        raise AssertionError('임시 편집 기록 경로가 아니므로 중단합니다.')
    first = make_raw(directory / 'A.dng')
    second = make_raw(directory / 'B.dng')
    originals = {p: sha256(p.read_bytes()).digest() for p in (first, second)}
    assert engine.source_dimensions(first) == (WIDTH, HEIGHT)
    with editor(app) as ui:
        open_folder(ui, first)
        check_buttons(ui, engine)
        developed, expected = check_edits(ui, engine)
        copied = check_sync(ui, app, first, second, developed)
    with editor(app) as ui:
        open_folder(ui, first)
        assert ui.settings() == developed
        np.testing.assert_array_equal(pixels(ui), expected)
        check_export(ui, app, directory / '무손실')
        ui.go_to_photo(second)
        wait_preview(ui)
        assert ui.settings() == copied
    assert all(sha256(p.read_bytes()).digest() == digest for p, digest in originals.items())
    print('통과 · 합성 DNG 필름 현상 4종, 보정과 구도 보존, 재시작, 선별 색감 복사, 1:1과 무손실 WebP')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-negative-') as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        run(Path(folder).resolve())
