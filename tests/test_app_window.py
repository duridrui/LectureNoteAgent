"""창 크기 정하기 시험 — 창을 띄우지 않고 계산만 본다."""

from lecture_note_agent.app import MIN_SIZE, window_size


def test_large_monitor_gets_a_large_16_9_window():
    w, h = window_size(2560, 1440)  # 배율 100% 2560×1440 모니터
    assert 1800 <= w <= 1900 and abs(w / h - 16 / 9) < 0.01


def test_full_hd_and_small_screens():
    w, h = window_size(1920, 1080)
    assert w > 1300 and abs(w / h - 16 / 9) < 0.01
    # 작은 노트북 화면에서는 최소 크기, 그래도 화면보다 크지 않게
    assert window_size(1366, 768) == MIN_SIZE
    w, h = window_size(900, 560)
    assert w <= 900 and h <= 560


def test_tall_or_ultrawide_screens_stay_on_screen():
    w, h = window_size(5120, 1440)  # 아주 넓은 모니터 — 높이에 맞춘다
    assert h <= 1440 * 0.85 and abs(w / h - 16 / 9) < 0.01
