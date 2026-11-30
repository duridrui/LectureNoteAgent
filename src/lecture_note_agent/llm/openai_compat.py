"""OpenAI 호환 Chat Completions 어댑터 — Groq 와 Ollama 가 함께 쓴다.

둘 다 /v1/chat/completions 에 같은 tool calling 형식을 받으므로 주소·키만 다르다.
"""

from __future__ import annotations

import json
import re
from typing import Any

import openai

from .base import LLMClient, LLMError, LLMReply, Message, ToolCall, ToolSpec, Usage

# Qwen3 같은 추론 모델은 답 앞에 <think>…</think> 를 붙인다. 노트에 섞이지 않게 걷어낸다.
_THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


class OpenAICompatClient(LLMClient):
    def __init__(self, *, key: str, label: str, base_url: str, api_key: str, model: str,
                 timeout: float = 300, max_retries: int = 4):
        self.key = key
        self.label = label
        self._model = model
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key or "none",
                                     timeout=timeout, max_retries=max_retries)

    def chat(self, system, messages, tools=None, max_tokens=4096) -> LLMReply:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *to_openai_messages(messages)],
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = [
                {"type": "function",
                 "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in tools
            ]
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except openai.AuthenticationError as e:
            raise LLMError("auth", f"{self.label} API 키가 맞지 않습니다.") from e
        except openai.RateLimitError as e:
            raise LLMError("rate_limit", f"{self.label} 사용량 한도에 걸렸습니다. 잠시 뒤 다시 해 주세요.") from e
        except openai.NotFoundError as e:
            raise LLMError("not_found", f"{self.label} 에 모델 '{self._model}' 이 없습니다.") from e
        except openai.APIConnectionError as e:
            raise LLMError("connection", f"{self.label} 에 연결하지 못했습니다.") from e
        except openai.BadRequestError as e:
            raise LLMError("bad_request", f"{self.label} 가 요청을 거절했습니다: {e}") from e
        except openai.APIError as e:
            raise LLMError("other", f"{self.label} 오류: {e}") from e
        return from_openai_response(resp)


def groq_client(api_key: str, model: str) -> OpenAICompatClient:
    if not api_key:
        raise LLMError("auth", "Groq API 키가 없습니다. 설정에서 넣어 주세요.")
    return OpenAICompatClient(key="Groq", label="Groq", base_url="https://api.groq.com/openai/v1",
                              api_key=api_key, model=model)


def ollama_client(url: str, model: str) -> OpenAICompatClient:
    # 로컬 모델은 느릴 수 있어 시간 한도를 넉넉히, 연결 실패는 바로 알린다(다시 시도 1번).
    return OpenAICompatClient(key="Ollama", label="Ollama Qwen", base_url=url.rstrip("/") + "/v1",
                              api_key="ollama", model=model, timeout=900, max_retries=1)


def to_openai_messages(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.text or "(빈 결과)"})
        elif m.role == "assistant":
            # 글이 없을 때: 도구 호출이 있으면 content 를 비워도 되지만, 둘 다 없으면 빈 글로 보낸다
            # (Ollama 는 content 가 null 이고 도구 호출도 없는 메시지를 400 으로 거절한다).
            msg: dict[str, Any] = {"role": "assistant", "content": m.text or (None if m.tool_calls else "")}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name,
                                  "arguments": c.invalid_arguments or json.dumps(c.arguments, ensure_ascii=False)}}
                    for c in m.tool_calls
                ]
            out.append(msg)
        else:
            out.append({"role": "user", "content": m.text})
    return out


def from_openai_response(resp: Any) -> LLMReply:
    if not resp.choices:
        raise LLMError("other", "모델이 빈 답을 보냈습니다.")
    choice = resp.choices[0]
    msg = choice.message
    calls: list[ToolCall] = []
    for i, tc in enumerate(msg.tool_calls or []):
        raw = tc.function.arguments or "{}"
        try:
            args = json.loads(raw)
            if not isinstance(args, dict):
                raise ValueError
            calls.append(ToolCall(id=tc.id or f"call_{i}", name=tc.function.name, arguments=args))
        except ValueError:
            calls.append(ToolCall(id=tc.id or f"call_{i}", name=tc.function.name, arguments={},
                                  invalid_arguments=raw))
    text = _THINK.sub("", msg.content or "").strip()
    stop = "tool" if calls else ("length" if choice.finish_reason == "length" else "end")
    u = resp.usage
    usage = Usage(getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0) if u else Usage()
    return LLMReply(text=text, tool_calls=tuple(calls), stop=stop, usage=usage)
