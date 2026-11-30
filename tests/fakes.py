"""시험용 가짜 LLM — 정해 둔 답을 차례로 내놓고, 받은 메시지를 기록한다. 가짜 MCP 파일 서버도 여기 둔다."""

from __future__ import annotations

from pathlib import Path

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent

from lecture_note_agent.llm.base import LLMReply, Message, ToolCall, Usage


def call(name: str, cid: str = "", **args) -> ToolCall:
    return ToolCall(id=cid or f"c_{name}", name=name, arguments=args)


def reply(text: str = "", *calls: ToolCall, stop: str | None = None) -> LLMReply:
    return LLMReply(text=text, tool_calls=tuple(calls), stop=stop or ("tool" if calls else "end"),
                    usage=Usage(10, 5))


class FakeClient:
    key = "Fake"
    label = "가짜 모델"

    def __init__(self, replies, default=None):
        self.replies = list(replies)
        self.default = default  # 답이 떨어지면 계속 낼 답(None 이면 오류)
        self.seen: list[list[Message]] = []
        self.systems: list[str] = []

    def chat(self, system, messages, tools=None, max_tokens=4096):
        self.systems.append(system)
        self.seen.append(list(messages))
        if self.replies:
            r = self.replies.pop(0)
        elif self.default is not None:
            r = self.default
        else:
            raise AssertionError("가짜 LLM 답이 떨어졌습니다")
        if isinstance(r, Exception):
            raise r
        return r(system, messages) if callable(r) else r


def fake_filesystem_server(log: list[str], *, without: tuple[str, ...] = (), listing: dict[str, str] | None = None):
    """server-filesystem 흉내 — 같은 도구 이름·같은 답 모양으로 실제 폴더를 읽고 쓴다(Node 없이, 프로세스 없이 붙는다).

    log 에는 불린 도구 이름이 쌓인다. move_file 은 '서버에는 있지만 앱이 부르지 않는 도구'를 시험하려고 둔다.
    listing 에 {"error": 글} 을 넣으면 목록이 그 오류로 실패하고, {"reply": 글} 을 넣으면 그 글을 목록으로 준다.
    """
    def said(text: str, error: bool = False) -> CallToolResult:  # 진짜 서버처럼 글을 그대로 담은 결과
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=error)

    def list_directory(path: str) -> CallToolResult:
        log.append("list_directory")
        if listing and "error" in listing:
            return said(listing["error"], error=True)
        if listing and "reply" in listing:
            return said(listing["reply"])
        if not Path(path).is_dir():
            code = "ENOTDIR: not a directory" if Path(path).exists() else "ENOENT: no such file or directory"
            return said(f"{code}, scandir '{path}'", error=True)
        return said("\n".join(f"[DIR] {c.name}" if c.is_dir() else f"[FILE] {c.name}"
                              for c in sorted(Path(path).iterdir())))

    def read_text_file(path: str) -> str:
        log.append("read_text_file")
        return Path(path).read_bytes().decode("utf-8")

    def write_file(path: str, content: str) -> str:
        log.append("write_file")
        if not Path(path).parent.is_dir():
            raise ValueError(f"Parent directory does not exist: {Path(path).parent}")
        Path(path).write_bytes(content.encode("utf-8"))
        return f"Successfully wrote to {path}"

    def create_directory(path: str) -> str:
        log.append("create_directory")
        Path(path).mkdir(parents=True, exist_ok=True)
        return f"Successfully created directory {path}"

    def move_file(source: str, destination: str) -> str:
        log.append("move_file")
        Path(source).rename(destination)
        return "moved"

    server = MCPServer("fake-filesystem")
    for tool in (list_directory, read_text_file, write_file, create_directory, move_file):
        if tool.__name__ not in without:
            server.add_tool(tool)
    return server
