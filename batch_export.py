"""화면과 독립적으로 사진별 설정을 적용하는 순차 내보내기."""

import engine


def run_batch(items, directory, options, cancel, progress):
    """진행 중인 사진은 끝까지 저장하고, 취소 시 시작하지 않은 항목을 돌려준다."""
    made, failed = [], []
    total = len(items)
    for index, (src, settings) in enumerate(items, 1):
        if cancel.is_set():
            return made, failed, items[index - 1:]
        progress.put((index, total, src.name))
        try:
            output = engine.output_name(src, directory, options)
            made.append(engine.export_one(src, output, settings, options))
        except Exception as exc:
            failed.append((src, str(exc) or type(exc).__name__))
    return made, failed, []
