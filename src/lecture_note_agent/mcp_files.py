"""filesystem MCP 서버를 띄우고 부르는 다리 (docs/design.md 2.5 · 6절).

이미 공개된 MCP 서버 @modelcontextprotocol/server-filesystem 을 자식 프로세스로 띄워 stdin/stdout 으로 말한다.

- 서버에는 허용 폴더 하나만 인자로 준다. 그 밖의 경로는 서버가 거부한다.
- 서버는 도구를 열 개 넘게 내놓지만(옮기기·고치기 포함) 여기서는 ALLOWED_TOOLS 네 개만 부른다.
  다른 이름은 서버에 보내지도 않는다.
- mcp SDK 는 asyncio 로 돌고 앱의 작업 스레드는 동기 코드다. 그래서 전용 스레드의 이벤트 루프에 연결을
  열어 두고 호출을 하나씩 건넨다. 연결은 연 태스크가 닫아야 해서(anyio 규칙) _serve 태스크가 끝까지 쥔다.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

SERVER_PACKAGE = "@modelcontextprotocol/server-filesystem"
SERVER_VERSION = "2.4.1"  # 응답 글 모양('[FILE] 이름')에 기대므로 판을 고정한다. Node.js 24 이상에서 돈다.
ALLOWED_TOOLS = ("list_directory", "read_text_file", "write_file", "create_directory")

NODE_DIR_ENV = "LNA_NODE_DIR"  # 소스에서 실행할 때 휴대용 Node 폴더를 가리키는 환경 변수
_SERVER_JS = Path("node_modules", *SERVER_PACKAGE.split("/"), "dist", "index.js")
_NODE_NAMES = ("node.exe", "bin/node", "node")  # 윈도우 zip · 맥/리눅스 묶음 · 그 밖


class McpError(Exception):
    """서버를 못 띄웠거나, 연결이 끊겼거나, 답이 없다. 사용자에게 그대로 보여 줄 수 있는 글."""


class McpToolError(McpError):
    """서버가 도구 호출을 오류로 돌려줬다(없는 파일·허용 폴더 밖 등). 글은 서버가 쓴 그대로."""


def bundled_node_dir(environ: Mapping[str, str] | None = None) -> Path | None:
    """함께 넣은 휴대용 Node 폴더. 설치본은 앱 폴더의 node, 소스 실행은 환경 변수가 가리키는 곳."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "node"
    env = (os.environ if environ is None else environ).get(NODE_DIR_ENV, "").strip()
    return Path(env) if env else None


def server_command(root: Path, *, node_dir: Path | None = None,
                   which: Callable[[str], str | None] = shutil.which) -> list[str]:
    """서버를 띄울 명령 [실행 파일, 인자…]. 못 찾으면 무엇이 없는지 적어 McpError.

    1) 휴대용 Node 폴더(node_dir): 그 안의 서버를 그 안의 Node 로 띄운다. 인터넷 없이 뜬다(design.md 5.3).
    2) 없으면 PATH 의 npx: 소스에서 실행할 때. 처음 한 번은 서버 패키지를 내려받는다.
    """
    node_dir = node_dir or bundled_node_dir()
    if node_dir is not None:
        server_js = node_dir / _SERVER_JS
        if not server_js.is_file():
            raise McpError(f"파일 도구(MCP 서버)가 없습니다: {server_js}")
        node = next((str(node_dir / n) for n in _NODE_NAMES if (node_dir / n).is_file()), None) or which("node")
        if not node:
            raise McpError(f"Node.js 를 찾지 못했습니다: {node_dir}")
        return [node, str(server_js), str(root)]
    if not which("npx"):
        raise McpError("파일 도구(MCP 서버)를 띄울 Node.js 가 없습니다. Node.js 24 이상을 설치하거나 "
                       f"휴대용 Node 폴더를 환경 변수 {NODE_DIR_ENV} 로 알려 주세요.")
    return ["npx", "-y", f"{SERVER_PACKAGE}@{SERVER_VERSION}", str(root)]


class McpFiles:
    """떠 있는 MCP 서버 하나. call() 은 어느 스레드에서 불러도 되고, 다 쓰면 close() 로 서버를 끈다."""

    def __init__(self, server: Any, *, start_timeout: float = 90.0, call_timeout: float = 30.0):
        """server: 띄울 명령(StdioServerParameters). 시험에서는 프로세스 없이 붙는 서버 객체도 받는다.

        start_timeout 이 긴 것은 npx 가 처음 한 번 서버 패키지를 내려받는 시간까지 기다리기 때문이다.
        """
        self._server = server
        self._call_timeout = call_timeout
        self._client: Client | None = None
        self._error: BaseException | None = None
        self._ready = threading.Event()
        self._loop = asyncio.new_event_loop()
        self._task: asyncio.Task[None] | None = None  # 루프 스레드 안에서 만든다
        self._closed = False
        # 서버가 stderr 에 쓴 글 — 못 떴을 때 이유를 보여 주려고 받아 둔다(화면 앱에는 stderr 가 없다).
        self._errlog = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
        self._thread = threading.Thread(target=self._run, name="lna-mcp", daemon=True)
        self._thread.start()
        started = self._ready.wait(start_timeout)
        if started and self._client is not None:
            return
        reason = "시간 안에 뜨지 않았습니다" if not started else _describe(self._error)
        said = self._server_said()
        self.close()
        raise McpError(f"파일 도구(MCP 서버)를 시작하지 못했습니다: {reason}" + (f" — {said}" if said else ""))

    # ── 루프 스레드 ─────────────────────────────────────────────
    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._task = self._loop.create_task(self._serve())
        try:
            self._loop.run_until_complete(self._task)
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        target = self._server
        if isinstance(target, StdioServerParameters):
            target = stdio_client(target, errlog=self._errlog)
        try:
            async with Client(target, read_timeout_seconds=self._call_timeout) as client:
                offered = {t.name for t in (await client.list_tools()).tools}
                missing = [n for n in ALLOWED_TOOLS if n not in offered]
                if missing:
                    raise McpError(f"서버에 필요한 도구가 없습니다: {', '.join(missing)}")
                self._client = client
                self._ready.set()
                await self._loop.create_future()  # close() 가 이 태스크를 취소할 때까지 연결을 쥐고 있는다
        except asyncio.CancelledError:  # close() — 위 async with 가 서버를 끄고 나온 뒤다
            pass
        except BaseException as e:  # 못 띄움·연결 실패·도중에 서버가 죽음 — 부른 쪽 스레드에 알린다
            self._error = e
        finally:
            self._client = None
            self._ready.set()

    # ── 부르는 쪽 ───────────────────────────────────────────────
    def call(self, name: str, **arguments: Any) -> str:
        """허용한 도구 하나를 부르고 서버가 준 글을 돌려준다."""
        if name not in ALLOWED_TOOLS:
            raise McpError(f"허용하지 않은 MCP 도구입니다: {name}")
        client = self._client
        if client is None:
            why = "이미 닫았습니다" if self._closed else _describe(self._error)
            raise McpError(f"파일 도구(MCP 서버)와 연결이 끊겼습니다: {why}")
        future = asyncio.run_coroutine_threadsafe(client.call_tool(name, arguments), self._loop)
        try:
            result = future.result(self._call_timeout + 5)  # SDK 자체 시간 제한이 먼저 걸리게 조금 더 기다린다
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise McpError(f"파일 도구(MCP 서버)가 {self._call_timeout:.0f}초 안에 답하지 않았습니다: {name}") from None
        except Exception as e:
            raise McpError(f"파일 도구(MCP 서버) 호출에 실패했습니다: {_describe(e)}") from e
        text = "\n".join(t for t in (getattr(c, "text", None) for c in result.content) if t is not None)
        if result.is_error:
            raise McpToolError(text or "서버가 이유 없이 거절했습니다")
        return text

    def close(self) -> None:
        """서버를 끄고 스레드를 거둔다. 뜨는 중이어도 멈추고, 여러 번 불러도 된다."""
        self._closed = True
        if self._thread.is_alive() and self._task is not None:
            try:
                self._loop.call_soon_threadsafe(self._task.cancel)
            except RuntimeError:  # 루프가 방금 닫혔다 — 이미 끝난 것
                pass
        self._thread.join(timeout=10)
        if not self._thread.is_alive():  # 아직 끝나지 않았으면 서버가 쓰는 중일 수 있어 그대로 둔다
            self._errlog.close()

    def _server_said(self) -> str:
        """서버가 stderr 에 남긴 마지막 줄들(못 떴을 때 이유)."""
        try:
            self._errlog.seek(0)
            lines = [ln.strip() for ln in self._errlog.read().splitlines() if ln.strip()]
        except (OSError, ValueError):
            return ""
        return " / ".join(lines[-3:])[:400]

    def __enter__(self) -> McpFiles:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _describe(e: BaseException | None) -> str:
    """예외를 한 줄로. 묶음 예외(ExceptionGroup)는 안의 첫 예외를 꺼낸다."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    if e is None:
        return "서버가 바로 꺼졌습니다"
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
