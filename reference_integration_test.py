"""합성 참고 사진으로 색감 적용과 편집 기록을 확인한다. python -B reference_integration_test.py"""

from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image

from cull_integration_test import editor, open_folder
from film_integration_test import wait_for, wait_preview


def make_photos(directory, reference):
    originals = directory / '사진'
    originals.mkdir()
    first, second = originals / 'A.png', originals / 'B.jpg'
    y, x = np.ogrid[:640, :960]
    rgb = np.empty((640, 960, 3), np.uint8)
    rgb[..., 0] = 22 + x // 6
    rgb[..., 1] = 18 + y // 5
    rgb[..., 2] = 21 + (x + y) // 11
    rgb[130:200, 510:590] = (255, 250, 230)
    Image.fromarray(rgb).save(first)
    Image.fromarray(rgb[::-1, :, ::-1]).save(second)
    cool = np.clip(rgb * [.65, 1.04, 1.18] + [0, 13, 36], 0, 255)
    Image.fromarray(cool.astype(np.uint8)).save(reference)
    return first, second


def preview(ui):
    wait_for(ui, lambda: ui.match_job is None)
    wait_preview(ui)
    return np.array(ui.display_photo(ui.after))


def prepare_edit(ui):
    ui.preset('Leica · Classic')
    ui.vars['exposure'].set(-.75)
    ui.changed('exposure')
    ui.auto_tone_button.invoke()
    wait_preview(ui)
    for key, value in (('temp', 13), ('bloom', 16), ('halation', 31)):
        ui.vars[key].set(value)
        ui.changed(key)
    ui.start_crop()
    ui.crop_choice.set('3:2')
    ui.crop_draft = (.125, .125, .875, .875)
    ui.accept_crop()
    wait_preview(ui)
    edited = ui.settings()
    assert edited.auto_before and edited.auto_before['exposure'] == -.75
    assert edited.temp == 13 and edited.halation == 31 and edited.bloom == 16
    assert edited.crop_ratio == '3:2' and not edited.color_match
    return edited


def check_match(ui, app, reference):
    from color_match import validate_match

    base = prepare_edit(ui)
    before = preview(ui)
    with patch.object(app.filedialog, 'askopenfilename', return_value=str(reference)):
        ui.reference_button.invoke()
    matched = preview(ui)
    saved = ui.settings()
    assert validate_match(saved.color_match)
    assert 0 < saved.match_strength <= 100
    assert saved == replace(base, color_match=saved.color_match, match_strength=saved.match_strength)
    assert np.abs(matched.astype(float) - before).mean() > .5
    assert ui.restore_settings(dict(asdict(saved), color_match={'version': 9})) == base
    assert ui.restore_settings(dict(asdict(saved), match_strength=float('nan'))) == saved
    ui.match_reference(reference.with_suffix('.missing'))
    np.testing.assert_array_equal(preview(ui), matched)
    assert ui.settings() == saved

    ui.toggle_match_preview()
    np.testing.assert_array_equal(preview(ui), before)
    assert ui.match_preview and not ui.auto_preview and ui.settings() == saved
    ui.toggle_match_preview()
    np.testing.assert_array_equal(preview(ui), matched)
    assert not ui.match_preview and ui.settings() == saved

    ui.undo_edit()
    np.testing.assert_array_equal(preview(ui), before)
    assert ui.settings() == base
    ui.redo_edit()
    np.testing.assert_array_equal(preview(ui), matched)
    assert ui.settings() == saved
    ui.match_reference(reference)
    np.testing.assert_array_equal(preview(ui), matched)
    assert ui.settings() == saved

    def strength(value):
        ui.vars['match_strength'].set(value)
        ui.changed('match_strength')
        pixels = preview(ui)
        assert ui.settings() == replace(saved, match_strength=value)
        return pixels

    np.testing.assert_array_equal(strength(0), before)
    full = strength(100)
    custom = 35 if saved.match_strength != 35 else 40
    partial = strength(custom)
    assert 0 < np.abs(partial.astype(float) - before).mean() < np.abs(full.astype(float) - before).mean()
    np.testing.assert_array_equal(strength(100), full)
    ui.remove_match()
    np.testing.assert_array_equal(preview(ui), before)
    assert not ui.settings().color_match
    with Image.open(reference) as image:
        with patch.object(app, 'read_clipboard', return_value=image.copy()) as read:
            ui.paste_reference()
            read.assert_called_once()
            preview(ui)
    np.testing.assert_array_equal(strength(saved.match_strength), matched)

    # 자동 보정만 취소할 때에도 참고 색감과 구도를 유지한다.
    ui.undo_auto()
    wait_preview(ui)
    assert ui.settings() == replace(saved, auto_before=None, **base.auto_before)
    ui.undo_edit()
    np.testing.assert_array_equal(preview(ui), matched)
    assert ui.settings() == saved
    ui.preset('Leica · Chrome')
    assert ui.settings().color_match == saved.color_match
    ui.undo_edit()
    np.testing.assert_array_equal(preview(ui), matched)
    # 기본 강도와 다른 값을 남겨 재시작 시 슬라이더 복구도 확인한다.
    np.testing.assert_array_equal(strength(custom), partial)
    return ui.settings(), partial


def check_switch(ui, first, second, saved):
    # 분석 도중 직접 바꾼 값이나 새로 연 사진에 이전 작업이 뒤늦게 적용되지 않아야 한다.
    with Image.open(second) as image:
        ui.match_reference(image.copy())
        ui.vars['temp'].set(18)
        ui.changed('temp')
        preview(ui)
        assert ui.settings() == replace(saved, temp=18)
        ui.undo_edit()
        preview(ui)
        assert ui.settings() == saved
        ui.match_reference(image.copy())
    assert ui.match_job is not None
    ui.go_to_photo(second)
    preview(ui)
    assert ui.source == second and not ui.settings().color_match
    ui.go_to_photo(first)
    preview(ui)
    assert ui.settings() == saved


def check_picks(ui, app, first, second, saved):
    ui.go_to_photo(second)
    preview(ui)
    ui.preset('CineStill 800T')
    ui.vars['exposure'].set(.45)
    ui.changed('exposure')
    other = ui.settings()
    ui.go_to_photo(first)
    preview(ui)
    ui.set_flags([first, second], 'pick')
    ui.root.update()
    assert ui.match_picks_button.winfo_ismapped()
    with patch.object(app.messagebox, 'askyesno', return_value=False) as confirm:
        ui.match_picks_button.invoke()
        assert ui.restore_settings(ui.edits[str(second)]) == other
        confirm.return_value = True
        ui.match_picks_button.invoke()
        assert confirm.call_count == 2
    expected = replace(other, color_match=saved.color_match, match_strength=saved.match_strength)
    assert ui.restore_settings(ui.edits[str(second)]) == expected
    assert ui.settings() == saved and set(ui.sync_history) == {second}
    ui.undo_sync()
    assert ui.restore_settings(ui.edits[str(second)]) == other
    ui.set_flags([second], '')
    assert not ui.match_picks_button.winfo_manager()
    ui.copy_look()
    ui.go_to_photo(second)
    preview(ui)
    ui.paste_look()
    assert ui.settings() == replace(other, **{key: getattr(saved, key) for key in app.LOOK_COPY_KEYS})
    ui.go_to_photo(first)
    preview(ui)
    assert ui.settings() == saved


def check_export(ui, app, destination):
    ui.native_button.invoke()
    wait_for(ui, lambda: ui.native_job is None)
    assert ui.native_image is not None and ui.native_image.size == (720, 480)
    native = np.array(ui.native_image)
    without = ui.render_native(ui.source, replace(ui.settings(), color_match=None))
    assert not np.array_equal(native, without)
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
    return native


def run(directory):
    import app
    if app.STATE.resolve() != directory / 'FilmLab' / 'edits.json':
        raise AssertionError('임시 편집 기록 경로가 아니므로 중단합니다.')
    with patch.object(app, 'read_clipboard', side_effect=AssertionError('실제 클립보드 접근 금지')):
        with TemporaryDirectory(prefix='palette-', dir=directory) as folder:
            reference = Path(folder) / 'private-reference.png'
            first, second = make_photos(directory, reference)
            original = {p: sha256(p.read_bytes()).digest() for p in (first, second, reference)}
            with editor(app) as ui:
                open_folder(ui, first)
                saved, matched = check_match(ui, app, reference)
                check_switch(ui, first, second, saved)
                check_picks(ui, app, first, second, saved)
                native = check_export(ui, app, directory / '처음')
            assert sha256(reference.read_bytes()).digest() == original[reference]
            record = app.STATE.read_text(encoding='utf-8')
            assert reference.name not in record and reference.parent.name not in record
            data = json.loads(record)[str(first)]
            assert data['color_match'] == json.loads(json.dumps(saved.color_match, allow_nan=False))
            assert data['match_strength'] == saved.match_strength

        # 참고 파일이 사라져도 사진별 보정값만으로 미리보기와 원본 해상도가 재현된다.
        assert not reference.exists()
        with editor(app) as ui:
            open_folder(ui, first)
            assert ui.settings() == saved
            np.testing.assert_array_equal(preview(ui), matched)
            np.testing.assert_array_equal(check_export(ui, app, directory / '다시'), native)
        assert all(sha256(p.read_bytes()).digest() == original[p] for p in (first, second))
    print('통과 · 참고 색감, 강도와 되돌리기, 모의 붙여넣기, 사진 전환과 선택 적용, 참고 파일 없는 재열기, 1:1과 WebP')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-reference-') as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
        run(Path(folder).resolve())
