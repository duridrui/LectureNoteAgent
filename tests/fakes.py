"""시험용 가짜 LLM — 정해 둔 답을 차례로 내놓고, 받은 메시지를 기록한다."""

from __future__ import annotations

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
