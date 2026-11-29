"""어댑터 형식 변환 시험 — 네트워크 없이 SDK 응답 모양만 흉내 낸다."""

from types import SimpleNamespace as NS

import pytest

from lecture_note_agent.llm import LLMError, Message, ToolCall, make_client
from lecture_note_agent.llm.claude import from_anthropic_response, to_anthropic_messages
from lecture_note_agent.llm.openai_compat import from_openai_response, to_openai_messages
from lecture_note_agent.settings import Settings

HISTORY = [
    Message("user", "노트를 만들어"),
    Message("assistant", "먼저 받아쓰기", tool_calls=(ToolCall("t1", "transcribe_audio", {}),
                                                ToolCall("t2", "read_pdf", {"pages": [1]}))),
    Message("tool", "전사 끝", tool_call_id="t1", tool_name="transcribe_audio"),
    Message("tool", "PDF 없음", tool_call_id="t2", tool_name="read_pdf", is_error=True),
]


def test_anthropic_merges_consecutive_tool_results():
    out = to_anthropic_messages(HISTORY)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    results = out[2]["content"]
    assert [b["tool_use_id"] for b in results] == ["t1", "t2"]
    assert results[1]["is_error"] is True
    assert out[1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "transcribe_audio", "input": {}}


def test_anthropic_response_parsing():
    resp = NS(content=[NS(type="text", text="받아쓰기 할게요"),
                       NS(type="tool_use", id="x", name="transcribe_audio", input={})],
              stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5))
    r = from_anthropic_response(resp)
    assert r.stop == "tool" and r.tool_calls[0].name == "transcribe_audio" and r.usage.input_tokens == 10


def test_openai_messages_shape():
    out = to_openai_messages(HISTORY)
    assert [m["role"] for m in out] == ["user", "assistant", "tool", "tool"]
    assert out[1]["tool_calls"][1]["function"]["arguments"] == '{"pages": [1]}'


def _oa(content=None, tool_calls=None, finish="stop"):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls), finish_reason=finish)],
              usage=NS(prompt_tokens=3, completion_tokens=4))


def test_openai_strips_think_and_keeps_bad_arguments():
    bad = NS(id="c1", function=NS(name="read_pdf", arguments="{pages: 1"))
    r = from_openai_response(_oa("<think>음…</think>\n좋아요", [bad], "tool_calls"))
    assert r.text == "좋아요"
    assert r.stop == "tool"
    assert r.tool_calls[0].invalid_arguments == "{pages: 1" and r.tool_calls[0].arguments == {}


def test_openai_length_stop():
    assert from_openai_response(_oa("잘림", None, "length")).stop == "length"


def test_missing_keys_are_reported_before_any_call():
    with pytest.raises(LLMError) as e:
        make_client(Settings(model="claude"))
    assert e.value.kind == "auth"
    with pytest.raises(LLMError):
        make_client(Settings(model="groq"))
    assert make_client(Settings(model="ollama")).key == "Ollama"
