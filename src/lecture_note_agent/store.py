"""강의 폴더 읽기·쓰기 — 에이전트가 파일에 닿는 유일한 길.

FolderStore 는 '폴더 하나'만 다루는 작은 인터페이스이고 구현이 둘이다.
- McpFolderStore: filesystem MCP 서버(@modelcontextprotocol/server-filesystem)를 거쳐 읽고 쓴다. 앱이 쓰는 판.
- LocalFolderStore: 파이썬 파일 입출력으로 직접 읽고 쓴다. Node.js 없이 돌리는 시험·명령줄용.
아래 규칙은 둘이 같은 코드(_GuardedStore)로 지키고, 파일에 닿는 네 동작(있는지·목록·읽기·쓰기)만 다르다.
에이전트·도구 코드는 인터페이스만 알아서 어느 판을 끼워도 고칠 곳이 없다.

권한 최소화(docs/design.md 6절)
- 강의 폴더 밖은 못 본다: 절대 경로·'..'·드라이브 문자·폴더 밖을 가리키는 바로가기(심볼릭 링크) 거부.
- 줄바꿈 같은 제어 문자가 든 이름 거부(목록을 한 줄에 하나로 읽는 쪽이 이름을 잘못 나누지 않게).
- 지우기·옮기기 없음. 쓰기는 글 파일(.md·.json·.txt·.html)만, 크기 상한.
  MCP 판은 서버에도 강의 폴더 하나만 허용 폴더로 주고, 서버 도구 중 네 개만 부른다(mcp_files.ALLOWED_TOOLS).
- 이미 있는 파일을 덮어쓰기 전에 confirm_overwrite 로 사용자에게 묻는다. 거절하면 쓰지 않는다.
  노트 md·html 처럼 함께 쓰는 묶음(write_texts)은 한 번만 묻고, 이번에 이 저장소로 쓴 파일은 다시 묻지 않는다.
"""

from __future__ import annotations

import os
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # mcp SDK 는 MCP 판을 열 때만 불러온다(open_mcp_store)
    from .mcp_files import McpFiles

WRITABLE_SUFFIXES = {".md", ".json", ".txt", ".html"}
MAX_WRITE_BYTES = 4 * 1024 * 1024  # html 노트는 받아쓰기 전문을 품어 md 보다 크다
MAX_READ_BYTES = 4 * 1024 * 1024

_LINE_BREAKS = "\x7f\x85\u2028\u2029"  # 아스키 제어 문자(< 0x20) 말고도 줄을 나누는 문자들

# 덮어쓰기 확인: 강의 폴더 안 상대 경로를 받아 '덮어써도 됨'이면 True
ConfirmFn = Callable[[str], bool]


class StoreError(Exception):
    """LLM 에게 그대로 돌려줄 수 있는 거절·실패 사유."""


class _Missing(StoreError):
    """파일 도구가 '그런 파일·폴더는 없다'고 분명히 답했다(다른 실패와 가른다)."""


@dataclass(frozen=True)
class Entry:
    name: str
    is_dir: bool
    size: int | None = None  # 바이트. 모르면 None(MCP 서버의 목록은 크기를 주지 않는다)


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
    def close(self) -> None:
        """다 쓴 뒤 정리(MCP 판은 서버를 끈다). 여러 번 불러도 된다."""
        ...


def refuse_all(_: str) -> bool:
    """기본 확인 함수 — 물어볼 수단이 없으면 덮어쓰지 않는다(안전한 쪽)."""
    return False


class _GuardedStore:
    """두 판이 함께 쓰는 규칙: 경로 검사 · 글 파일만 · 크기 상한 · 덮어쓰기 확인.

    아래 클래스는 이미 검사를 통과한 실제 경로(강의 폴더 안)로 _stat·_ls·_read·_put 만 채운다.
    """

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
        # 줄바꿈·줄 나눔 문자가 든 이름은 한 줄에 하나인 파일 목록에서 두 이름처럼 읽힐 수 있다.
        if any(ch < " " or ch in _LINE_BREAKS for p in parts for ch in p):
            raise StoreError("제어 문자가 든 이름은 쓸 수 없습니다")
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
        st = self._stat(d)
        if st is None or not st.is_dir:
            raise StoreError(f"폴더가 아닙니다: {path}")
        # 임시 파일(.lna-*.tmp) 등 숨김 이름은 보이지 않게, 폴더 먼저·이름순
        shown = [e for e in self._ls(d) if not e.name.startswith(".")]
        return sorted(shown, key=lambda e: (not e.is_dir, e.name))

    def exists(self, path: str) -> bool:
        try:
            return self._stat(self._resolve(path)) is not None
        except StoreError:
            return False

    def read_text(self, path: str) -> str:
        f = self._resolve(path)
        st = self._stat(f)
        if st is None or st.is_dir:
            raise StoreError(f"파일이 없습니다: {path}")
        if st.size is not None and st.size > MAX_READ_BYTES:
            raise StoreError(f"파일이 너무 큽니다({st.size // 1024}KB): {path}")
        return self._read(f)

    # ── 쓰기 ────────────────────────────────────────────────────
    def write_text(self, path: str, text: str) -> bool:
        return self.write_texts({path: text})

    def write_texts(self, files: dict[str, str]) -> bool:
        """모두 검사한 뒤, 이미 있는 파일(이번에 쓴 것 말고)이 있으면 그 첫 파일 이름으로 한 번만 묻는다."""
        checked = [self._writable(path, text) for path, text in files.items()]
        old = [f for f, _, existed in checked if existed and f not in self._mine]
        if old and not self._confirm(self.rel(old[0])):
            return False
        for f, data, _ in checked:
            self._put(f, data)
            self._mine.add(f)
        return True

    def close(self) -> None:
        """정리할 것이 없다(MCP 판만 서버를 끈다)."""

    def _writable(self, path: str, text: str) -> tuple[Path, bytes, bool]:
        """쓸 수 있는지 검사하고 (실제 경로, 쓸 내용, 이미 있는 파일인가)를 돌려준다."""
        f = self._resolve(path)
        if f == self.root or f.suffix.lower() not in WRITABLE_SUFFIXES:
            raise StoreError(f"글 파일({', '.join(sorted(WRITABLE_SUFFIXES))})만 쓸 수 있습니다: {path}")
        data = text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise StoreError(f"쓰려는 내용이 너무 큽니다({len(data) // 1024}KB)")
        st = self._stat(f)
        if st is not None and st.is_dir:
            raise StoreError(f"같은 이름의 폴더가 있습니다: {path}")
        return f, data, st is not None

    # ── 파일에 닿는 네 동작 — 아래 클래스가 채운다 ───────────────
    def _stat(self, f: Path) -> Entry | None:
        """있으면 Entry, 없으면 None."""
        raise NotImplementedError

    def _ls(self, d: Path) -> list[Entry]:
        raise NotImplementedError

    def _read(self, f: Path) -> str:
        raise NotImplementedError

    def _put(self, f: Path, data: bytes) -> None:
        """파일을 통째로 쓴다(없는 윗폴더는 만든다)."""
        raise NotImplementedError


class LocalFolderStore(_GuardedStore):
    """파이썬 파일 입출력으로 직접 읽고 쓰는 판."""

    def _stat(self, f: Path) -> Entry | None:
        if not f.exists():
            return None
        is_dir = f.is_dir()
        return Entry(f.name, is_dir, None if is_dir else f.stat().st_size)

    def _ls(self, d: Path) -> list[Entry]:
        return [e for e in map(self._stat, d.iterdir()) if e is not None]

    def _read(self, f: Path) -> str:
        return f.read_text(encoding="utf-8", errors="replace")

    def _put(self, f: Path, data: bytes) -> None:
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


def _same_name(a: str, b: str) -> bool:
    """파일 시스템이 같은 파일로 볼 수 있는 이름인가 — 대소문자와 한글 자모 조합 방식(NFC/NFD)을 무시한다.

    윈도우·맥은 '노트_Claude.md' 와 '노트_claude.md' 를 같은 파일로 본다. 다르다고 보면 덮어쓰기 질문을 건너뛰게 된다.
    """
    return unicodedata.normalize("NFC", a).casefold() == unicodedata.normalize("NFC", b).casefold()


class McpFolderStore(_GuardedStore):
    """filesystem MCP 서버를 거쳐 읽고 쓰는 판 (docs/design.md 2.5).

    서버는 list_directory·read_text_file·write_file·create_directory 네 도구로만 부른다.
    경로는 위 규칙으로 먼저 검사한 실제 경로를 넘기고, 서버도 허용 폴더 밖이면 거부한다(두 겹).
    """

    def __init__(self, root: Path, files: McpFiles, confirm_overwrite: ConfirmFn = refuse_all):
        super().__init__(root, confirm_overwrite)
        self._files = files

    def close(self) -> None:
        self._files.close()

    def _call(self, tool: str, **arguments: str) -> str:
        from .mcp_files import McpError, McpToolError

        try:
            return self._files.call(tool, **arguments)
        except McpError as e:
            # 서버 글에는 강의 폴더의 전체 경로(사용자 이름 포함)가 들어 있다 — LLM 에게 가기 전에 지운다.
            text = str(e).replace(str(self.root), "(강의 폴더)")
            # 서버(Node.js)는 없는 경로를 'ENOENT: …'·'ENOTDIR: …' 로 시작하는 글로 알린다.
            missing = isinstance(e, McpToolError) and str(e).startswith(("ENOENT:", "ENOTDIR:"))
            raise (_Missing if missing else StoreError)(text) from e

    def _stat(self, f: Path) -> Entry | None:
        if f == self.root:
            return Entry(".", True)
        try:
            siblings = self._ls(f.parent)
        except _Missing:
            return None  # 윗폴더가 없다 → 이 경로도 없다
        # 그 밖의 실패(연결 끊김·시간 초과·권한)는 그대로 올린다. '없다'로 읽으면 있는 파일을 묻지 않고 덮어쓰게 된다.
        return next((e for e in siblings if _same_name(e.name, f.name)), None)

    def _ls(self, d: Path) -> list[Entry]:
        # 서버 답은 한 줄에 하나: '[DIR] 이름' 또는 '[FILE] 이름'. 크기는 주지 않는다(크기 도구는 허용 목록 밖).
        # '\n' 으로만 나눈다(splitlines 는 이름 안의 다른 줄 나눔 문자에서도 끊는다). 모르는 모양의 줄이 있으면
        # 목록을 믿지 않고 멈춘다 — 빠뜨린 이름이 '없는 파일'로 읽히면 덮어쓰기 질문을 건너뛰기 때문이다.
        out = []
        reply = self._call("list_directory", path=str(d))
        for line in reply.split("\n") if reply else ():
            kind, _, name = line.partition(" ")
            if kind not in ("[DIR]", "[FILE]") or not name:
                raise StoreError(f"파일 도구가 준 폴더 목록을 읽지 못했습니다: {self.rel(d)}")
            out.append(Entry(name, kind == "[DIR]"))
        return out

    def _read(self, f: Path) -> str:
        text = self._call("read_text_file", path=str(f))
        if len(text.encode("utf-8")) > MAX_READ_BYTES:  # 서버가 크기를 미리 알려 주지 않아 읽은 뒤에 본다
            raise StoreError(f"파일이 너무 큽니다: {self.rel(f)}")
        return text

    def _put(self, f: Path, data: bytes) -> None:
        if f.parent != self.root:
            self._call("create_directory", path=str(f.parent))  # 이미 있어도 된다
        self._call("write_file", path=str(f), content=data.decode("utf-8"))


def mcp_store_problem() -> str:
    """MCP 판을 열 수 없는 이유(Node.js 나 서버가 없음). 열 수 있으면 빈 글 — 일을 시작하기 전에 물어본다."""
    from .mcp_files import McpError, server_command

    try:
        server_command(Path("."))
    except McpError as e:
        return str(e)
    return ""


def open_mcp_store(root: Path, confirm_overwrite: ConfirmFn = refuse_all) -> McpFolderStore:
    """강의 폴더 하나만 허용 폴더로 MCP 서버를 띄워 저장소를 연다. 못 띄우면 StoreError. 다 쓰면 close()."""
    from mcp.client.stdio import StdioServerParameters

    from .mcp_files import McpError, McpFiles, server_command

    root.mkdir(parents=True, exist_ok=True)  # 서버는 없는 폴더를 허용 폴더로 받지 않는다
    root = root.resolve()
    try:
        command, *args = server_command(root)
        files = McpFiles(StdioServerParameters(command=command, args=args))
    except McpError as e:
        raise StoreError(str(e)) from e
    return McpFolderStore(root, files, confirm_overwrite)
