"""LLM 공통 인터페이스.

에이전트 루프는 이 모듈의 타입만 안다. Claude·Groq·Ollama 의 메시지 형식 차이는
각 어댑터(claude.py, openai_compat.py)가 이 타입으로 바꿔 숨긴다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ToolSpec:
    """LLM 에게 보여 주는 도구 한 개 (이름·설명·JSON Schema 인자)."""
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # 모델이 JSON 이 아닌 인자를 내면 원문을 남겨 에이전트가 모델에게 되돌려 준다.
    invalid_arguments: str | None = None


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    # role == "tool" 일 때: 어느 호출의 결과인지
    tool_call_id: str = ""
    tool_name: str = ""
    is_error: bool = False


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class LLMReply:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    # "end"(다 함) · "tool"(도구 호출) · "length"(최대 길이에서 잘림)
    stop: Literal["end", "tool", "length"] = "end"
    usage: Usage = field(default_factory=Usage)

    def as_message(self) -> Message:
        return Message(role="assistant", text=self.text, tool_calls=self.tool_calls)


class LLMError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 LLM 오류.

    kind: auth(키 틀림) · rate_limit(사용량 초과) · connection(연결 안 됨) ·
          not_found(모델 없음) · bad_request · other
    """

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class LLMClient(Protocol):
    label: str   # 화면에 보일 이름 ("Claude Haiku 5.5")
    key: str     # 파일 이름 등에 쓸 짧은 이름 ("Claude")

    def chat(self, system: str, messages: list[Message], tools: list[ToolSpec] | None = None,
             max_tokens: int = 4096) -> LLMReply: ...
