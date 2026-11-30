"""강의 폴더 읽기·쓰기 — 에이전트가 파일에 닿는 유일한 길.

FolderStore 는 '폴더 하나'만 다루는 작은 인터페이스다. 지금은 LocalFolderStore(파이썬 파일 입출력)이고,
같은 인터페이스의 MCP 판(@modelcontextprotocol/server-filesystem)으로 바꿔 끼울 자리다.
에이전트·도구 코드는 이 인터페이스만 알아서 바꿔 끼워도 고칠 곳이 없다.

권한 최소화(docs/design.md 6절)
- 강의 폴더 밖은 못 본다: 절대 경로·'..'·드라이브 문자·폴더 밖을 가리키는 바로가기(심볼릭 링크) 거부.
- 지우기·옮기기 없음. 쓰기는 글 파일(.md·.json·.txt·.html)만, 크기 상한.
- 이미 있는 파일을 덮어쓰기 전에 confirm_overwrite 로 사용자에게 묻는다. 거절하면 쓰지 않는다.
  노트 md·html 처럼 함께 쓰는 묶음(write_texts)은 한 번만 묻고, 이번에 이 저장소로 쓴 파일은 다시 묻지 않는다.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Protocol

WRITABLE_SUFFIXES = {".md", ".json", ".txt", ".html"}
MAX_WRITE_BYTES = 4 * 1024 * 1024  # html 노트는 받아쓰기 전문을 품어 md 보다 크다
MAX_READ_BYTES = 4 * 1024 * 1024

# 덮어쓰기 확인: 강의 폴더 안 상대 경로를 받아 '덮어써도 됨'이면 True
ConfirmFn = Callable[[str], bool]


class StoreError(Exception):
    """LLM 에게 그대로 돌려줄 수 있는 거절·실패 사유."""


@dataclass(frozen=True)
class Entry:
    name: str
    is_dir: bool
    size: int = 0


class FolderStore(Protocol):
    def list_dir(self, path: str = ".") -> list[Entry]: ...
    def read_text(self, path: str) -> str: ...
    def exists(self, path: str) -> bool: ...
    def write_text(self, path: str, text: str) -> bool:
        """썼으면 True, 사용자가 덮어쓰기를 거절했으면 False."""
        ...
    def write_texts(self, files: dict[str, str]) -> bool:
        """여러 파일을 한 묶음으로 — 덮어쓰기는 한 번만 묻고, 거절하면 하나도 쓰지 않는다."""
        ...


def refuse_all(_: str) -> bool:
    """기본 확인 함수 — 물어볼 수단이 없으면 덮어쓰지 않는다(안전한 쪽)."""
    return False


class LocalFolderStore:
    def __init__(self, root: Path, confirm_overwrite: ConfirmFn = refuse_all):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root.resolve()
        self._confirm = confirm_overwrite
        self._mine: set[Path] = set()  # 이 저장소로 이번에 쓴 파일 — 다시 써도 묻지 않는다

    # ── 경로 검사 ───────────────────────────────────────────────
    def _resolve(self, path: str) -> Path:
        raw = (path or ".").strip()
        # 어느 OS 에서 돌든 Windows·POSIX 두 방식의 절대 경로를 모두 거부한다.
        if PureWindowsPath(raw).is_absolute() or PureWindowsPath(raw).drive or PurePosixPath(raw).is_absolute():
            raise StoreError(f"강의 폴더 안의 상대 경로만 쓸 수 있습니다: {path}")
        parts = PureWindowsPath(raw).parts  # '\\' 와 '/' 를 둘 다 나눈다
        if any(p == ".." for p in parts):
            raise StoreError(f"강의 폴더 밖('..')으로 나갈 수 없습니다: {path}")
        # 숨김·설정 폴더(.vscode/settings.json 등)에 쓰면 다른 프로그램이 그걸 실행할 수 있고,
        # ':' 는 Windows 에서 숨은 데이터 스트림(노트.md:x)이 된다 → 둘 다 막는다.
        if any((p.startswith(".") and p != ".") or ":" in p for p in parts):
            raise StoreError(f"숨김 파일·폴더나 ':' 가 든 이름은 쓸 수 없습니다: {path}")
        target = self.root.joinpath(*[p for p in parts if p not in ("", ".")])
        # 바로가기가 폴더 밖을 가리키면 resolve 결과가 root 밖으로 나간다.
        real = target.resolve()
        if real != self.root and not real.is_relative_to(self.root):
            raise StoreError(f"강의 폴더 밖을 가리키는 경로입니다: {path}")
        # 바로가기를 따라간 실제 경로도 같은 규칙으로 한 번 더 본다(글자 검사와 실제 경로가 다를 수 있음).
        if any(p.startswith(".") or ":" in p for p in real.relative_to(self.root).parts):
            raise StoreError(f"숨김 파일·폴더를 가리키는 경로입니다: {path}")
        return real

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix() or "."

    # ── 읽기 ────────────────────────────────────────────────────
    def list_dir(self, path: str = ".") -> list[Entry]:
        d = self._resolve(path)
        if not d.is_dir():
            raise StoreError(f"폴더가 아닙니다: {path}")
        out = []
        for child in sorted(d.iterdir(), key=lambda c: (not c.is_dir(), c.name)):
            if child.name.startswith("."):
                continue  # 임시 파일(.lna-*.tmp) 등은 보이지 않게
            out.append(Entry(child.name, child.is_dir(), 0 if child.is_dir() else child.stat().st_size))
        return out

    def exists(self, path: str) -> bool:
        try:
            return self._resolve(path).exists()
        except StoreError:
            return False

    def read_text(self, path: str) -> str:
        f = self._resolve(path)
        if not f.is_file():
            raise StoreError(f"파일이 없습니다: {path}")
        if f.stat().st_size > MAX_READ_BYTES:
            raise StoreError(f"파일이 너무 큽니다({f.stat().st_size // 1024}KB): {path}")
        return f.read_text(encoding="utf-8", errors="replace")

    # ── 쓰기 ────────────────────────────────────────────────────
    def write_text(self, path: str, text: str) -> bool:
        return self.write_texts({path: text})

    def write_texts(self, files: dict[str, str]) -> bool:
        """모두 검사한 뒤, 이미 있는 파일(이번에 쓴 것 말고)이 있으면 그 첫 파일 이름으로 한 번만 묻는다."""
        checked = [self._writable(path, text) for path, text in files.items()]
        old = [f for f, _ in checked if f.exists() and f not in self._mine]
        if old and not self._confirm(self.rel(old[0])):
            return False
        for f, data in checked:
            self._replace(f, data)
            self._mine.add(f)
        return True

    def _writable(self, path: str, text: str) -> tuple[Path, bytes]:
        f = self._resolve(path)
        if f == self.root or f.suffix.lower() not in WRITABLE_SUFFIXES:
            raise StoreError(f"글 파일({', '.join(sorted(WRITABLE_SUFFIXES))})만 쓸 수 있습니다: {path}")
        data = text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise StoreError(f"쓰려는 내용이 너무 큽니다({len(data) // 1024}KB)")
        if f.is_dir():
            raise StoreError(f"같은 이름의 폴더가 있습니다: {path}")
        return f, data

    @staticmethod
    def _replace(f: Path, data: bytes) -> None:
        f.parent.mkdir(parents=True, exist_ok=True)
        # 임시 파일에 쓰고 바꿔치기 — 쓰다가 꺼져도 반쯤 쓴 노트가 남지 않게.
        fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".lna-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, f)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
