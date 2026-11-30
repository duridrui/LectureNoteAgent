"""설치본(PyInstaller)의 진입 스크립트 — 화면 앱을 띄우기만 한다."""

import os
import sys

# 창 모드로 묶은 실행 파일에는 콘솔이 없어 sys.stdout·sys.stderr 가 None 이다.
# 진행 막대처럼 거기에 쓰는 라이브러리(모델 내려받기 등)가 죽지 않게 버리는 곳으로 돌린다.
for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))

from lecture_note_agent.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
