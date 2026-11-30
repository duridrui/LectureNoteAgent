"""Claude (Anthropic Messages API) 어댑터."""

from __future__ import annotations

from typing import Any

import anthropic

from .base import LLMClient, LLMError, LLMReply, Message, ToolCall, ToolSpec, Usage


class ClaudeClient(LLMClient):
    key = "Claude"

    # 시간 한도 300초 — 긴 노트를 합치는 호출(출력 한도 32,000토큰)도 한 번에 끝낼 수 있게
    def __init__(self, api_key: str, model: str, label: str = "Claude Haiku 5.5", timeout: float = 300):
        if not api_key:
            raise LLMError("auth", "Claude API 키가 없습니다. 설정에서 넣어 주세요.")
        self.label = label
        self._model = model
        # SDK 가 429·5xx 를 retry-after 에 맞춰 다시 시도한다.
        self._client = anthropic.Anthropic(api_key=api_key, max_retries=4, timeout=timeout)

    def chat(self, system, messages, tools=None, max_tokens=4096) -> LLMReply:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
        }
        if tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools
            ]
        elif _supports_effort(self._model):
            # 도구 없는 짧은 일(구간 노트·합치기·채점)은 생각을 적게 하게 한다.
            # Haiku 5.5 는 생각이 기본으로 켜져 있고 생각도 max_tokens 를 쓰므로, 생각이 길면 글이 비거나 끊긴다.
            kwargs["output_config"] = {"effort": "low"}
        try:
            resp = self._client.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise LLMError("auth", "Claude API 키가 맞지 않습니다.") from e
        except anthropic.RateLimitError as e:
            raise LLMError("rate_limit", "Claude 사용량 한도에 걸렸습니다. 잠시 뒤 다시 해 주세요.") from e
        except anthropic.NotFoundError as e:
            raise LLMError("not_found", f"Claude 모델 '{self._model}' 을 찾지 못했습니다.") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("connection", "Claude 에 연결하지 못했습니다. 인터넷을 확인해 주세요.") from e
        except anthropic.BadRequestError as e:
            raise LLMError("bad_request", f"Claude 가 요청을 거절했습니다: {e}") from e
        except anthropic.APIError as e:
            raise LLMError("other", f"Claude 오류: {e}") from e
        return from_anthropic_response(resp)


def _supports_effort(model: str) -> bool:
    """effort 를 받는 모델인지. 옛 모델(Claude 3·Haiku 4.5 등)은 effort 를 주면 요청을 거절한다."""
    return not model.startswith(("claude-3", "claude-haiku-4", "claude-sonnet-4-5", "claude-opus-4-1"))


def to_anthropic_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """공통 Message → Anthropic 형식.

    Anthropic 은 도구 결과를 user 메시지의 tool_result 블록으로 받고,
    연속된 같은 역할 메시지를 허용하지 않으므로 이어진 도구 결과는 한 user 메시지로 묶는다.
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.text or "(빈 결과)"}
            if m.is_error:
                block["is_error"] = True
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) \
                    and all(b.get("type") == "tool_result" for b in out[-1]["content"]):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.text:
                blocks.append({"type": "text", "text": m.text})
            for c in m.tool_calls:
                blocks.append({"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "…"}]})
        else:
            out.append({"role": "user", "content": m.text})
    return out


def from_anthropic_response(resp: Any) -> LLMReply:
    """응답 → 공통 LLMReply. thinking 블록은 버리고 글·도구 호출만 남긴다.
    출력 한도에서 끊기면 stop="length" 로 알려 부른 쪽이 짧은 글을 그대로 쓰지 않게 하고,
    안전 거절(refusal)은 LLMError 로 바꾼다."""
    if resp.stop_reason == "refusal":
        raise LLMError("refused", "Claude 가 이 요청에 답하지 않았습니다(안전 거절). 다른 모델로 해 보세요.")
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in resp.content:
        if block.type == "text":
            texts.append(block.text)
        elif block.type == "tool_use":
            args = block.input if isinstance(block.input, dict) else {}
            calls.append(ToolCall(id=block.id, name=block.name, arguments=args))
    stop = {"tool_use": "tool", "max_tokens": "length", "model_context_window_exceeded": "length"}.get(
        resp.stop_reason, "end")
    usage = Usage(getattr(resp.usage, "input_tokens", 0) or 0, getattr(resp.usage, "output_tokens", 0) or 0)
    return LLMReply(text="\n".join(texts).strip(), tool_calls=tuple(calls), stop=stop, usage=usage)
