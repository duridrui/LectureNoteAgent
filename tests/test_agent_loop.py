from fakes import FakeClient, call, reply

from lecture_note_agent.agent.loop import Tool, ToolError, run_agent
from lecture_note_agent.llm.base import LLMError, ToolCall, ToolSpec
from lecture_note_agent.stt import Cancelled


def tool(name, fn, required=()):
    return Tool(ToolSpec(name, f"{name} 도구", {"type": "object", "properties": {}, "required": list(required)}), fn)


def last_tool_text(client):
    return client.seen[-1][-1].text


def test_runs_tools_until_model_stops():
    events = []
    client = FakeClient([reply("먼저 봅니다", call("echo", x="안녕")), reply("다 했습니다")])
    res = run_agent(client, "sys", "목표", [tool("echo", lambda a: a["x"] * 2, ["x"])], on_event=events.append)
    assert res.status == "done" and res.tool_calls == 1 and res.final_text == "다 했습니다"
    assert last_tool_text(client) == "안녕안녕"
    assert [e.kind for e in events] == ["thinking", "say", "tool_start", "tool_end", "thinking", "say", "finished"]
    assert res.usage.input_tokens == 20


def test_bad_calls_are_returned_to_model_not_raised():
    def boom(_):
        raise RuntimeError("깨짐")

    def refuse(_):
        raise ToolError("그 파일은 못 씁니다")

    client = FakeClient([
        reply("", call("nope")),
        reply("", ToolCall("c1", "echo", {}, invalid_arguments="{깨진")),
        reply("", call("echo")),                    # 필수 인자 빠짐
        reply("", call("boom"), call("refuse")),    # 한 번에 두 도구
        reply("끝"),
    ])
    tools = [tool("echo", lambda a: "x", ["x"]), tool("boom", boom), tool("refuse", refuse)]
    res = run_agent(client, "s", "g", tools)
    assert res.status == "done" and res.tool_calls == 5
    errs = [m for m in res.messages if m.role == "tool"]
    assert all(m.is_error for m in errs)
    assert "모르는 도구" in errs[0].text and "JSON" in errs[1].text and "필수 인자" in errs[2].text
    assert "RuntimeError: 깨짐" in errs[3].text and "그 파일은 못 씁니다" in errs[4].text


def test_long_results_truncated():
    client = FakeClient([reply("", call("big")), reply("끝")])
    run_agent(client, "s", "g", [tool("big", lambda a: "가" * 100)], max_result_chars=10)
    text = last_tool_text(client)
    assert text.startswith("가" * 10) and "90자 생략" in text


def test_stops_at_call_limit():
    client = FakeClient([], default=reply("", call("echo")))
    res = run_agent(client, "s", "g", [tool("echo", lambda a: "x")], max_tool_calls=3)
    assert res.status == "limit" and res.tool_calls == 3 and "상한" in res.error


def test_nudges_once_when_outputs_missing():
    done = {"note": False}
    client = FakeClient([reply("끝인가요"), reply("", call("write")), reply("이제 끝")])
    tools = [tool("write", lambda a: done.update(note=True) or "썼음")]
    res = run_agent(client, "s", "g", tools, check_done=lambda: None if done["note"] else "노트 파일이 없습니다")
    assert res.status == "done" and client.seen[1][-1].text == "노트 파일이 없습니다"

    client = FakeClient([reply("끝"), reply("그래도 끝")])
    res = run_agent(client, "s", "g", [], check_done=lambda: "노트 파일이 없습니다")
    assert res.status == "incomplete" and res.error == "노트 파일이 없습니다"


def test_length_cut_gets_one_hint():
    client = FakeClient([reply("잘린 답", stop="length"), reply("끝")])
    res = run_agent(client, "s", "g", [])
    assert res.status == "done" and "잘렸습니다" in client.seen[1][-1].text


def test_llm_errors():
    res = run_agent(FakeClient([LLMError("auth", "키가 틀림")]), "s", "g", [])
    assert res.status == "failed" and res.error == "키가 틀림"

    def fatal(_):
        raise LLMError("connection", "연결 안 됨")

    def busy(_):
        raise LLMError("rate_limit", "잠시 뒤")

    res = run_agent(FakeClient([reply("", call("f"))]), "s", "g", [tool("f", fatal)])
    assert res.status == "failed" and res.error == "연결 안 됨"
    client = FakeClient([reply("", call("b")), reply("끝")])
    res = run_agent(client, "s", "g", [tool("b", busy)])
    assert res.status == "done" and "잠시 뒤" in last_tool_text(client)


def test_cancel_between_steps_and_inside_tool():
    flag = {"stop": False}
    client = FakeClient([reply("", call("a"), call("b"))])
    res = run_agent(client, "s", "g", [tool("a", lambda _: flag.update(stop=True) or "x"), tool("b", lambda _: "y")],
                    cancelled=lambda: flag["stop"])
    assert res.status == "cancelled" and res.tool_calls == 1

    def slow(_):
        raise Cancelled()

    res = run_agent(FakeClient([reply("", call("s"))]), "s", "g", [tool("s", slow)])
    assert res.status == "cancelled"
