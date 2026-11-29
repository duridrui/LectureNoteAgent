import json

import pytest
from fakes import FakeClient, call, reply

from lecture_note_agent.agent.lecture import LectureJob, run_lecture
from lecture_note_agent.agent.loop import ToolError
from lecture_note_agent.agent.prompts import MERGE_SYSTEM, NOTE_SECTION_SYSTEM
from lecture_note_agent.settings import Settings
from lecture_note_agent.store import LocalFolderStore

TRANSCRIPT = "# 시험\n[00:00] 신경망 소개\n[05:00] 퍼셉트론은 중요합니다 시험에 나옵니다\n[10:50] 역전파\n[15:00] 기울기\n"
Q = {"type": "단답형", "question": "역전파란?", "answer": "기울기 전달", "rubric": "기울기 언급", "pages": [1, "x"]}


def dispatching(agent_replies):
    """도구 안 LLM 호출(구간 노트·합치기)은 지시문으로 구별해 답하고, 나머지는 에이전트 대본대로."""
    script = list(agent_replies)

    def answer(system, messages):
        if system == NOTE_SECTION_SYSTEM:
            return reply("### 주제 (00:00~05:00)\n- 개념")
        if system == MERGE_SYSTEM:
            return reply("# 시험 강의 노트\n\n## 한눈에 요약\n- 요약")
        return script.pop(0)
    return FakeClient([], default=answer)


def make_job(tmp_path, client, confirm=lambda p: False):
    store = LocalFolderStore(tmp_path / "시험", confirm_overwrite=confirm)
    store.write_text("전사.txt", TRANSCRIPT)
    return LectureJob("시험", store, client, Settings())


def test_full_run_from_existing_transcript(tmp_path):
    events = []
    client = dispatching([
        reply("", call("list_directory")),
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("read_text_file", path="노트_Fake.md")),
        reply("", call("save_questions", questions=[Q])),
        reply("노트와 문제를 저장했습니다."),
    ])
    job = make_job(tmp_path, client)
    res = run_lecture(job, on_event=events.append)
    assert res.status == "done", res.error
    assert all(e.kind != "tool_error" for e in events), [e.detail for e in events if e.kind == "tool_error"]
    note = job.store.read_text("노트_Fake.md")
    assert note.startswith("# 시험 강의 노트\n\n> 만든 날") and "PDF 없음" in note
    data = json.loads(job.store.read_text("문제_Fake.json"))
    assert data["questions"] == [{**{k: Q[k] for k in ("type", "question", "answer", "rubric")}, "pages": [1]}]
    # 녹음·PDF 가 없으면 그 도구는 아예 보이지 않는다
    assert {t.spec.name for t in job.tools()} >= {"note_section"} and "transcribe_audio" not in {
        t.spec.name for t in job.tools()} and "read_pdf" not in {t.spec.name for t in job.tools()}


def test_tool_guards(tmp_path):
    job = make_job(tmp_path, dispatching([]))
    with pytest.raises(ToolError, match="구간이 없습니다"):
        job.note_section({"section": 1})
    job.transcript_sections({})
    with pytest.raises(ToolError, match="1~2"):
        job.note_section({"section": 9})
    with pytest.raises(ToolError, match=r"\[1, 2\]"):
        job.merge_notes({})
    with pytest.raises(ToolError, match="객관식은 choices"):
        job.save_questions({"questions": [{**Q, "type": "객관식"}]})
    with pytest.raises(ToolError, match="answer"):
        job.save_questions({"questions": [{**Q, "answer": " "}]})
    assert job.read_text_file({"path": "전사.txt", "offset": 5}).startswith(TRANSCRIPT[5:15])


def test_overwrite_refused_is_reported_to_model(tmp_path):
    job = make_job(tmp_path, dispatching([]))
    job.store.write_text("문제_Fake.json", "{}")
    with pytest.raises(ToolError, match="덮어쓰기를 거절"):
        job.save_questions({"questions": [Q]})
    assert job.store.read_text("문제_Fake.json") == "{}"


def test_needs_audio_or_transcript(tmp_path):
    job = LectureJob("빈 강의", LocalFolderStore(tmp_path / "빈"), dispatching([]), Settings())
    with pytest.raises(ValueError, match="전사.txt"):
        run_lecture(job)
