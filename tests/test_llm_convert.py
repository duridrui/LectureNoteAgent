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


def test_anthropic_thinking_only_cut_off_is_reported_as_length():
    # 생각에 출력 한도를 다 써서 글 없이 끝난 답 — 빈 글을 '정상'으로 넘기지 않는다
    resp = NS(content=[NS(type="thinking", thinking="", signature="s")], stop_reason="max_tokens",
              usage=NS(input_tokens=10, output_tokens=2048))
    r = from_anthropic_response(resp)
    assert r.stop == "length" and r.text == ""
    with pytest.raises(LLMError) as e:
        from_anthropic_response(NS(content=[], stop_reason="refusal", usage=NS(input_tokens=1, output_tokens=0)))
    assert e.value.kind == "refused"


def test_claude_lowers_effort_only_for_calls_without_tools():
    from lecture_note_agent.llm.base import ToolSpec
    from lecture_note_agent.llm.claude import ClaudeClient
    sent = []
    ok = NS(content=[NS(type="text", text="노트")], stop_reason="end_turn", usage=NS(input_tokens=1, output_tokens=1))
    client = ClaudeClient("sk-ant-test-0000", "claude-haiku-5-5")
    client._client = NS(messages=NS(create=lambda **kw: sent.append(kw) or ok))
    client.chat("s", [Message("user", "구간 노트")], None, max_tokens=8000)
    client.chat("s", [Message("user", "목표")], [ToolSpec("t", "도구", {"type": "object", "properties": {}})])
    assert sent[0]["output_config"] == {"effort": "low"} and sent[0]["max_tokens"] == 8000
    assert "output_config" not in sent[1]
    old = ClaudeClient("sk-ant-test-0000", "claude-haiku-4-5")
    old._client = client._client
    old.chat("s", [Message("user", "x")])
    assert "output_config" not in sent[2]


def test_openai_messages_shape():
    out = to_openai_messages(HISTORY)
    assert [m["role"] for m in out] == ["user", "assistant", "tool", "tool"]
    assert out[1]["tool_calls"][1]["function"]["arguments"] == '{"pages": [1]}'
    # 글도 도구 호출도 없는 답은 null 이 아니라 빈 글로 보낸다(Ollama 가 null 을 거절)
    assert to_openai_messages([Message("assistant", "")]) == [{"role": "assistant", "content": ""}]
    assert to_openai_messages([Message("assistant", "", tool_calls=(ToolCall("t", "x", {}),))])[0]["content"] is None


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
