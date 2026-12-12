"""임시 사진만으로 격자 선별, 페이지 이동, 오류와 종료를 확인한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

from cull_gallery import CullGallery, PAGE


def wait_for_tiles(win):
    end = time.monotonic() + 8
    while win.jobs:
        win.update()
        assert time.monotonic() < end
        time.sleep(.01)


def run(root, directory):
    files = [directory / f'사진_{i:03d}.png' for i in range(4*PAGE+1)]
    for i, path in enumerate(files[:-1]):
        Image.new('RGB', (300, 220), (i, 10, 20)).save(path)
    files[-1].write_bytes(b'broken')
    app = SimpleNamespace(root=root, files=files, source=files[PAGE+2], flags={},
                          go_to_photo=Mock(), export_picks=Mock())

    def set_flags(paths, flag):
        app.flags.update(dict.fromkeys(paths, flag))
        app.source = files[0]  # 메인 필터에서 현재 사진이 바뀌는 경우

    app.set_flags = set_flags

    def open_gallery():
        app.gallery = win = CullGallery(app)
        win.attributes('-alpha', 0)
        win.update()
        return win

    def key(name, state=0):
        win._key(SimpleNamespace(keysym=name, state=state, widget=win))

    win = open_gallery()
    wait_for_tiles(win)
    assert not app.flags and win.offset == PAGE and len(win.visible) == PAGE
    assert win.cache[files[PAGE]].size == (185, 116)
    win.geometry('805x575')
    win.update()
    for card in win.cards:
        assert card.tile.height() <= card.winfo_height()-33
    win.cards[2].event_generate('<Button-1>', x=15, y=15)
    win.cards[5].event_generate('<Shift-Button-1>', x=40, y=40)
    assert app.flags == dict.fromkeys(files[PAGE+2:PAGE+6], 'pick')
    assert win.index == PAGE+5 and '4장' in win.export_button.cget('text')
    key('Right')
    key('x')
    assert app.flags[files[PAGE+6]] == 'reject'
    key('u')
    assert not app.flags[files[PAGE+6]]
    key('p')
    assert app.flags[files[PAGE+6]] == 'pick'
    key('space')
    assert not app.flags[files[PAGE+6]]
    key('a', 4)
    assert sum(v == 'pick' for v in app.flags.values()) == PAGE
    key('x')
    win.clear_button.invoke()
    assert [v for v in app.flags.values() if v] == ['reject']
    win.filters['reject'].invoke()
    assert win.visible == [files[PAGE+6]]
    key('p')
    assert not win.visible and win.edit_button.instate(['disabled'])
    key('Return')
    assert app.gallery is win
    win.filters['pick'].invoke()
    assert win.visible == [files[PAGE+6]]
    win.filters['all'].invoke()
    for _ in range(4):
        win.next.invoke()
        wait_for_tiles(win)
        assert len(win.cache) <= PAGE * 3
    assert win.cache[files[-1]] is None
    assert not app.export_picks.called and not app.go_to_photo.called
    key('Prior')
    key('Return')
    app.go_to_photo.assert_called_once_with(files[3*PAGE])
    assert app.gallery is None and win.pool is None and not win.jobs
    win = open_gallery()
    win.export_button.invoke()
    app.export_picks.assert_called_once_with()
    assert app.gallery is None and files[PAGE+6].is_file()
    win = open_gallery()
    for _ in range(6):
        win.turn(1)
        win.turn(-1)
    win.close()
    assert not win.jobs and win.pool is None
    root.update()


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-cull-grid-') as temp:
        root = tk.Tk()
        root.attributes('-alpha', 0)
        errors = []
        root.report_callback_exception = lambda kind, exc, tb: errors.append(exc)
        try:
            root.update()
            run(root, Path(temp))
        finally:
            root.destroy()
        assert not errors, errors
    print('통과 · 격자 선별, 단축키, 필터와 페이지, 손상 사진, 내보내기 호출, 창 종료')
