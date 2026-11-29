"""화면 없이 돌리는 명령줄 — 시험해 보는 용도.

  python -m lecture_note_agent.cli run --title 강의_01 --audio 녹음.m4a --pdf 강의.pdf --model ollama
  python -m lecture_note_agent.cli set-key claude      (키를 화면에 안 보이게 입력받아 설정 파일에 저장)

키는 명령 인자로 받지 않는다(셸 기록에 남지 않게).
"""

from __future__ import annotations

import argparse
import getpass
import sys
import time
from dataclasses import replace
from pathlib import Path

from .agent.lecture import LectureJob, note_file, questions_file, run_lecture
from .agent.loop import AgentEvent
from .llm import LLMError, make_client
from .paths import lecture_dir, safe_folder_name
from .settings import MODEL_LABELS, load_settings, mask_secret, save_settings, settings_path, with_env_keys
from .store import LocalFolderStore
from .transcript import TRANSCRIPT_FILE

_ICON = {"tool_start": "→", "tool_end": "  ✓", "tool_error": "  ✗", "say": "💬", "nudge": "↻", "finished": "■"}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔·파이프(cp949)에서 한글·기호가 깨지거나 죽지 않게
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="lecture-note-agent-cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="강의 한 편 처리")
    r.add_argument("--title", required=True, help="강의 이름(강의 폴더 이름이 됨)")
    r.add_argument("--audio", type=Path, help="녹음 파일(없으면 강의 폴더의 전사.txt 사용)")
    r.add_argument("--pdf", type=Path, help="강의 PDF(선택)")
    r.add_argument("--model", choices=list(MODEL_LABELS), help="설정의 모델 대신")
    r.add_argument("--stt", choices=["local", "groq"], help="설정의 받아쓰기 방식 대신")
    r.add_argument("--root", type=Path, help="강의 폴더들의 위치(기본 문서\\LectureNoteAgent)")
    r.add_argument("--max-calls", type=int, default=24)
    r.add_argument("--yes", action="store_true", help="이미 있는 파일을 묻지 않고 덮어씀")
    k = sub.add_parser("set-key", help="API 키 저장(입력은 화면에 안 보임)")
    k.add_argument("provider", choices=["claude", "groq"])
    k.add_argument("--config", type=Path, help="설정 파일 경로(기본 %%APPDATA%%\\LectureNoteAgent\\settings.json)")
    args = p.parse_args(argv)
    return _set_key(args) if args.cmd == "set-key" else _run(args)


def _set_key(args: argparse.Namespace) -> int:
    path = args.config or settings_path()
    if sys.stdin is not None and not sys.stdin.isatty():
        # 파이프·스크립트로 넣을 때. Windows getpass 는 콘솔만 읽어 파이프 입력을 기다리며 멈춘다.
        key = sys.stdin.readline().strip()
    else:
        key = getpass.getpass(f"{args.provider} API 키(입력이 안 보여도 정상): ").strip()
    if not key:
        print("키가 비어 있어 저장하지 않았습니다.", file=sys.stderr)
        return 1
    field = f"{args.provider}_api_key"
    save_settings(replace(load_settings(path), **{field: key}), path)
    print(f"저장했습니다: {path} ({field} = {mask_secret(key)})")
    return 0


def _run(args: argparse.Namespace) -> int:
    settings = with_env_keys(load_settings())
    settings = replace(settings, model=args.model or settings.model, stt=args.stt or settings.stt)
    folder = (args.root / safe_folder_name(args.title)) if args.root else lecture_dir(args.title)
    if args.audio is None and not (folder / TRANSCRIPT_FILE).is_file():
        # 저장소를 만들면 폴더가 생기므로 그 전에 거른다(오타 난 강의 이름으로 빈 폴더가 남지 않게).
        print(f"--audio 를 주거나 {folder} 에 {TRANSCRIPT_FILE} 이 있어야 합니다.", file=sys.stderr)
        return 2
    store = LocalFolderStore(folder, confirm_overwrite=(lambda _: True) if args.yes else _ask_overwrite)
    try:
        client = make_client(settings)
    except LLMError as e:
        print(f"모델을 쓸 수 없습니다: {e}", file=sys.stderr)
        return 2

    shown = {"stt": -1}

    def progress(what: str, frac: float) -> None:
        step = int(frac * 10)
        if step != shown["stt"]:
            shown["stt"] = step
            print(f"    {what} {step * 10}%", flush=True)

    t0 = time.monotonic()

    def on_event(e: AgentEvent) -> None:
        if e.kind == "thinking":
            return
        detail = e.detail.replace("\n", " ")[:160]
        tool = f"{e.tool} " if e.tool else ""
        print(f"[{time.monotonic() - t0:6.0f}s #{e.calls:02d}] {_ICON.get(e.kind, e.kind)} {tool}{detail}", flush=True)

    job = LectureJob(args.title, store, client, settings, audio=args.audio, pdf=args.pdf, on_progress=progress)
    print(f"강의 폴더: {store.root}\n모델: {client.label} · 받아쓰기: {settings.stt}", flush=True)
    try:
        res = run_lecture(job, on_event=on_event, max_tool_calls=args.max_calls)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("취소했습니다.", file=sys.stderr)
        return 130
    made = [n for n in (note_file(client), questions_file(client)) if store.exists(n)]
    print(f"\n결과: {res.status}{' — ' + res.error if res.error else ''}\n"
          f"도구 호출 {res.tool_calls}번 · 토큰 입력 {res.usage.input_tokens} / 출력 {res.usage.output_tokens} · "
          f"{time.monotonic() - t0:.0f}초\n만든 파일: {', '.join(str(store.root / n) for n in made) or '없음'}")
    return 0 if res.status == "done" else 1


def _ask_overwrite(rel: str) -> bool:
    if not sys.stdin or not sys.stdin.isatty():
        print(f"    {rel} 이 이미 있어 덮어쓰지 않습니다(--yes 로 덮어쓰기).", flush=True)
        return False
    return input(f"    {rel} 이 이미 있습니다. 덮어쓸까요? [y/N] ").strip().lower() in ("y", "yes", "ㅛ")


if __name__ == "__main__":
    sys.exit(main())
