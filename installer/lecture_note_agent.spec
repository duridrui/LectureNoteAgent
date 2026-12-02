# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 묶음 정의 — 폴더 하나(onedir), 콘솔 없는 창 모드.

  python -m PyInstaller installer/lecture_note_agent.spec     (보통은 installer/build.ps1 이 부른다)

함께 넣는 것
- 화면 파일(ui/): app.py 가 자기 모듈 옆 ui/index.html 을 찾으므로 같은 자리(lecture_note_agent/ui)에 둔다.
- 휴대용 Node.js 와 filesystem MCP 서버(installer/build/node, build.ps1 이 만든다): 앱은 묶음 안
  node/node.exe 와 node/node_modules/… 를 찾는다(mcp_files.bundled_node_dir). 이 배치를 바꾸면 앱도 바꿔야 한다.
- 로컬 받아쓰기(faster-whisper): 빌드하는 파이썬에 설치돼 있을 때만 넣는다. GPU 용 CUDA DLL(cuBLAS·cuDNN)은 크기
  때문에 넣지 않는다. GPU 가 있는 PC 에서는 앱이 처음 받아쓸 때 받아 두고(gpu.py), 없으면 CPU 로 받아쓴다.
"""
import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

HERE = Path(SPECPATH)
SRC = HERE.parent / "src"
NODE = HERE / "build" / "node"
SERVER_JS = NODE / "node_modules" / "@modelcontextprotocol" / "server-filesystem" / "dist" / "index.js"

for needed in (NODE / "node.exe", SERVER_JS):
    if not needed.is_file():
        raise SystemExit(f"휴대용 Node 폴더가 준비되지 않았습니다: {needed} — installer/build.ps1 로 빌드하세요.")

datas = [
    (str(SRC / "lecture_note_agent" / "ui"), "lecture_note_agent/ui"),
    (str(NODE), "node"),
]
hiddenimports = []
if importlib.util.find_spec("faster_whisper"):
    # stt.py 가 함수 안에서 늦게 불러오므로 빠지지 않게 이름을 적어 둔다.
    hiddenimports.append("faster_whisper")
    # 라이브러리에 딸린 자료 파일(assets/)은 파이썬 코드가 아니라서 따로 넣어야 한다.
    datas += collect_data_files("faster_whisper")

a = Analysis(
    [str(HERE / "launch.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "_pytest"],  # 시험 도구는 묶지 않는다(_pytest 는 pytest 의 속 패키지)
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="LectureNoteAgent",
    console=False,
    icon=str(HERE / "app.ico"),  # 실행 파일·바로가기·창 제목줄에 보이는 아이콘(원본 그림은 app.svg)
    upx=False,  # 압축한 실행 파일은 백신이 잘못 잡는 일이 잦다. 설치 파일이 어차피 한 번 압축한다.
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="LectureNoteAgent")
