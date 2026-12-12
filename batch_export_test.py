"""임시 폴더와 합성 사진만 사용하는 일괄 내보내기 회귀 테스트."""

from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event

from PIL import Image

import engine
from batch_export import run_batch


def check_batch(root):
    first, second = root / '사진.png', root / '다른 폴더' / '사진.png'
    second.parent.mkdir()
    Image.linear_gradient('L').resize((160, 120)).convert('RGB').save(first)
    original = first.read_bytes()
    second.write_bytes(original)
    broken = root / '손상.png'
    broken.write_bytes(b'broken')
    edits = engine.Settings(exposure=.7, rotation=7, vertical=-5, crop_ratio='1:1',
                            crop_box=(.1, .2, .8, .9), halation=35)
    items = [(first, engine.Settings()), (broken, engine.Settings()), (second, edits)]
    options = engine.ExportOptions(quality=91)
    existing = engine.output_name(first, root, options)
    existing.write_bytes(b'keep')
    cancel, progress = Event(), SimpleQueue()
    made, failed, skipped = run_batch(items, root, options, cancel, progress)
    assert len(made) == len(set(made)) == 2 and existing.read_bytes() == b'keep'
    assert len(failed) == 1 and failed[0][0] == broken and failed[0][1] and not skipped
    assert [progress.get_nowait() for _ in items] == [
        (i, len(items), src.name) for i, (src, _) in enumerate(items, 1)]
    assert progress.empty()
    for path, (src, settings) in zip(made, (items[0], items[2])):
        reference = engine.export_one(src, root / '개별' / path.name, settings, options)
        assert path.read_bytes() == reference.read_bytes()
    with Image.open(made[0]) as a, Image.open(made[1]) as b:
        assert a.size == (160, 120) and b.width == b.height < 120

    # 첫 사진이 시작되는 시점에 취소해 실행 속도의 영향을 받지 않게 한다.
    class CancelOnStart(SimpleQueue):
        def put(self, value):
            super().put(value)
            cancel.set()

    progress = CancelOnStart()
    made, failed, skipped = run_batch(items, root / '중단', options, cancel, progress)
    assert len(made) == 1 and made[0].is_file() and not failed and skipped == items[1:]
    assert progress.get_nowait() == (1, 3, first.name) and progress.empty()
    assert run_batch(items, root, options, cancel, progress) == ([], [], items)
    assert progress.empty() and first.read_bytes() == second.read_bytes() == original


if __name__ == '__main__':
    with TemporaryDirectory(prefix='FilmLab-batch-') as folder:
        check_batch(Path(folder))
    print('통과 · 사진별 보정과 구도, 동일 이름 처리, 실패 후 계속, 진행률, 취소와 원본 보존')
