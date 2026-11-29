"""에이전트 루프 — LLM 에게 목표와 도구를 주고, 도구 호출 → 결과 전달을 끝날 때까지 되풀이한다.

모델(Claude·Groq·Ollama)이나 도구 내용은 모른다. llm.base 의 공통 타입과 Tool 목록만 안다.

미리 정한 예외 상황
- 모르는 도구·JSON 이 아닌 인자·필수 인자 빠짐 → 오류 결과를 LLM 에게 돌려줘 스스로 고치게 한다.
- 도구가 실패(예외) → 앱은 멈추지 않고 오류 문장을 LLM 에게 돌려준다.
- 도구 결과가 너무 김 → max_result_chars 에서 자르고 잘렸다고 적는다(문맥·토큰 한도 보호).
- 끝내지 않고 계속 돎 → 도구 호출 max_tool_calls 번에서 멈춘다(status="limit").
- 할 일을 다 안 하고 끝냄 → check_done 이 빠진 것을 알려 주면 max_nudges 번까지 다시 재촉한다.
- 답이 길이 한도에서 잘림 → 짧게 나눠 쓰라고 한 번 알린다.
- 키 틀림·연결 안 됨 같은 LLM 오류 → 되풀이해도 소용없으므로 바로 끝낸다(status="failed").
- 사용자가 취소 → LLM 호출·도구 실행 사이마다 cancelled() 를 보고 멈춘다(status="cancelled").
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from ..llm.base import LLMClient, LLMError, Message, ToolCall, ToolSpec, Usage
from ..stt import Cancelled

# 도구 안에서 LLM 을 부를 때 이 오류가 나면 다음 호출도 똑같이 실패한다 → 루프를 끝낸다.
FATAL_LLM_ERRORS = {"auth", "not_found", "connection"}

Status = Literal["done", "incomplete", "limit", "cancelled", "failed"]
EventKind = Literal["thinking", "say", "tool_start", "tool_end", "tool_error", "nudge", "finished"]


class ToolError(Exception):
    """도구가 LLM 에게 돌려줄 거절·실패 사유(사용자 잘못이 아니라 LLM 이 고칠 수 있는 것)."""


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    run: Callable[[dict[str, Any]], str]


@dataclass(frozen=True)
class AgentEvent:
    """진행 화면·CLI 로 보내는 알림 한 개."""
    kind: EventKind
    calls: int            # 지금까지 쓴 도구 호출 수
    tool: str = ""
    detail: str = ""


@dataclass
class AgentResult:
    status: Status
    final_text: str = ""
    tool_calls: int = 0
    usage: Usage = field(default_factory=Usage)
    error: str = ""
    messages: list[Message] = field(default_factory=list)


def run_agent(
    client: LLMClient,
    system: str,
    goal: str,
    tools: list[Tool],
    *,
    max_tool_calls: int = 24,
    max_result_chars: int = 6000,
    max_tokens: int = 4096,
    check_done: Callable[[], str | None] | None = None,
    max_nudges: int = 1,
    on_event: Callable[[AgentEvent], None] = lambda e: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> AgentResult:
    by_name = {t.spec.name: t for t in tools}
    specs = [t.spec for t in tools]
    messages: list[Message] = [Message(role="user", text=goal)]
    result = AgentResult(status="done", messages=messages)
    nudges = 0
    length_cut = False

    def finish(status: Status, error: str = "") -> AgentResult:
        result.status, result.error = status, error
        on_event(AgentEvent("finished", result.tool_calls, detail=error or status))
        return result

    while True:
        if cancelled():
            return finish("cancelled")
        on_event(AgentEvent("thinking", result.tool_calls))
        try:
            reply = client.chat(system, messages, specs, max_tokens=max_tokens)
        except LLMError as e:
            return finish("failed", str(e))
        result.usage = _add(result.usage, reply.usage)
        messages.append(reply.as_message())
        if reply.text:
            result.final_text = reply.text
            on_event(AgentEvent("say", result.tool_calls, detail=reply.text))

        if reply.tool_calls:
            for call in reply.tool_calls:
                if result.tool_calls >= max_tool_calls:
                    return finish("limit", f"도구 호출 상한({max_tool_calls}번)에 닿아 멈췄습니다.")
                if cancelled():
                    return finish("cancelled")
                result.tool_calls += 1
                try:
                    messages.append(_run_tool(by_name, call, max_result_chars, result.tool_calls, on_event))
                except Cancelled:
                    return finish("cancelled")
                except LLMError as e:  # 도구 안의 LLM 호출이 되풀이해도 안 될 오류로 실패
                    return finish("failed", str(e))
            continue

        if reply.stop == "length" and not length_cut:
            length_cut = True
            note = "답이 길이 한도에서 잘렸습니다. 긴 내용은 도구로 나눠서 처리하고, 할 일을 이어서 하세요."
            on_event(AgentEvent("nudge", result.tool_calls, detail=note))
            messages.append(Message(role="user", text=note))
            continue

        missing = check_done() if check_done else None
        if missing and nudges < max_nudges:
            nudges += 1
            on_event(AgentEvent("nudge", result.tool_calls, detail=missing))
            messages.append(Message(role="user", text=missing))
            continue
        return finish("incomplete", missing) if missing else finish("done")


def _run_tool(by_name: dict[str, Tool], call: ToolCall, max_chars: int, n: int,
              on_event: Callable[[AgentEvent], None]) -> Message:
    on_event(AgentEvent("tool_start", n, tool=call.name, detail=_short_args(call.arguments)))
    try:
        tool = by_name.get(call.name)
        if tool is None:
            raise ToolError(f"모르는 도구입니다: {call.name}. 쓸 수 있는 도구: {', '.join(by_name)}")
        if call.invalid_arguments is not None:
            raise ToolError(f"인자가 올바른 JSON 객체가 아닙니다: {call.invalid_arguments[:200]}")
        missing = [k for k in tool.spec.parameters.get("required", []) if k not in call.arguments]
        if missing:
            raise ToolError(f"필수 인자가 빠졌습니다: {', '.join(missing)}")
        text = tool.run(call.arguments)
    except (Cancelled, LLMError) as e:
        if isinstance(e, LLMError) and e.kind not in FATAL_LLM_ERRORS:
            return _error(call, str(e), n, on_event)  # 사용량 초과 등은 LLM 이 다시 시도하게
        raise
    except ToolError as e:
        return _error(call, str(e), n, on_event)
    except Exception as e:  # 예상 못 한 도구 오류도 앱을 멈추지 않고 LLM 에게 알린다
        return _error(call, f"{type(e).__name__}: {e}", n, on_event)
    text = _truncate(text, max_chars)
    on_event(AgentEvent("tool_end", n, tool=call.name, detail=text[:200]))
    return Message(role="tool", text=text, tool_call_id=call.id, tool_name=call.name)


def _error(call: ToolCall, text: str, n: int, on_event: Callable[[AgentEvent], None]) -> Message:
    on_event(AgentEvent("tool_error", n, tool=call.name, detail=text))
    return Message(role="tool", text=f"오류: {text}", tool_call_id=call.id, tool_name=call.name, is_error=True)


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n…(결과가 길어 {max_chars}자에서 잘랐습니다. 뒤 {len(text) - max_chars}자 생략)"


def _short_args(args: dict[str, Any], limit: int = 120) -> str:
    s = json.dumps(args, ensure_ascii=False)
    return s if len(s) <= limit else s[:limit] + "…"


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(a.input_tokens + b.input_tokens, a.output_tokens + b.output_tokens)
