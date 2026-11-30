"""화면 실행 진입점 — pywebview 창 하나에 ui/index.html 을 띄운다.

  python -m lecture_note_agent.app          (개발 중 화면 확인: --debug 를 붙이면 개발자 도구)

창 크기는 모니터 크기에 맞춘다(화면 폭의 약 72%, 시안과 같은 16:9). 2560×1440 모니터를
배율 100%로 쓰면 1200×675 창은 너무 작아서다. 창 안의 글자·부품은 app.js 가 창 크기에 맞춰
키운다(Windows 배율 설정에 기대지 않음).
"""

from __future__ import annotations

import sys
from pathlib import Path

from .gui_api import Api

UI_INDEX = Path(__file__).resolve().parent / "ui" / "index.html"
WIN_BG = "#0E1014"  # 화면 시안의 창 바탕색 — 그리기 전 흰 화면이 번쩍이지 않게
DESIGN_SIZE = (1200, 675)  # 화면 시안의 창 크기(모니터 크기를 모를 때)
MIN_SIZE = (1000, 600)

# pywebview 파일 고르기 칸 형식: '설명 (*.확장자;*.확장자)'
FILE_TYPES = {
    "audio": ("녹음 파일 (*.m4a;*.mp3;*.wav;*.flac;*.ogg;*.webm;*.mp4;*.aac;*.wma)", "모든 파일 (*.*)"),
    "pdf": ("강의 PDF (*.pdf)",),
}


def window_size(screen_w: int, screen_h: int) -> tuple[int, int]:
    """모니터 폭의 약 72%, 16:9. 높이가 모니터의 85%를 넘으면 높이에 맞추고, 최소 크기는 지키되 모니터보다 크지 않게."""
    w = round(screen_w * 0.72)
    h = round(w * 9 / 16)
    if h > screen_h * 0.85:
        h = int(screen_h * 0.85)
        w = round(h * 16 / 9)
    w = min(max(w, MIN_SIZE[0]), screen_w)
    h = min(max(h, MIN_SIZE[1]), screen_h)
    return w, h


def main() -> int:
    import webview

    holder: dict[str, object] = {}

    def pick(kind: str) -> str | None:
        window = holder["window"]
        chosen = window.create_file_dialog(webview.FileDialog.OPEN, file_types=FILE_TYPES[kind])
        return str(chosen[0]) if chosen else None

    try:
        screen = webview.screens[0]
        width, height = window_size(int(screen.width), int(screen.height))
    except Exception:  # 모니터 크기를 못 읽으면 시안 크기로
        width, height = DESIGN_SIZE
    api = Api(pick=pick)
    holder["window"] = webview.create_window(
        "LectureNote Agent", url=str(UI_INDEX), js_api=api,
        width=width, height=height, min_size=MIN_SIZE, resizable=True,
        background_color=WIN_BG, text_select=True, zoomable=True,
    )
    webview.start(debug="--debug" in sys.argv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
