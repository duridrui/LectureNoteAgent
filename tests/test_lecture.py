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
            return reply("### 주제 (00:00~05:00)\n- 개념 (p.-)")
        if system == MERGE_SYSTEM:
            return reply("# 시험 강의 노트\n\n## 한눈에 요약\n- 요약 (p.-)\n- 둘째 (p.? 없음)\n- 셋째 (p.3)")
        return script.pop(0)
    return FakeClient([], default=answer)


def make_job(tmp_path, client, confirm=lambda p: False):
    store = LocalFolderStore(tmp_path / "시험", confirm_overwrite=confirm)
    store.write_text("전사.txt", TRANSCRIPT)
    return LectureJob("시험", store, client, Settings())


def old_file(job, name, text):
    """앞선 실행이 남긴 파일(이 저장소가 쓴 파일은 다시 묻지 않으므로 직접 만든다)."""
    (job.store.root / name).write_text(text, encoding="utf-8")


def test_full_run_from_existing_transcript(tmp_path):
    events = []
    client = dispatching([
        reply("", call("list_directory")),
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("read_text_file", path="노트_fake.md")),
        reply("", call("save_questions", questions=[Q])),
        reply("노트와 문제를 저장했습니다."),
    ])
    job = make_job(tmp_path, client)
    res = run_lecture(job, on_event=events.append)
    assert res.status == "done", res.error
    assert all(e.kind != "tool_error" for e in events), [e.detail for e in events if e.kind == "tool_error"]
    note = job.store.read_text("노트_fake.md")
    assert note.startswith("# 시험 강의 노트\n\n> 만든 날") and "PDF 없음" in note
    assert "(p.-)" not in note and "없음)" not in note and "- 요약\n- 둘째\n- 셋째 (p.3)" in note  # 모델이 남긴 빈 쪽수 표시는 저장 전에 지운다
    data = json.loads(job.store.read_text("문제_fake.json"))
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
    old_file(job, "문제_fake.json", "{}")
    with pytest.raises(ToolError, match="덮어쓰기를 거절"):
        job.save_questions({"questions": [Q]})
    assert job.store.read_text("문제_fake.json") == "{}"


def test_cut_off_or_empty_section_note_is_an_error_the_agent_retries(tmp_path):
    """생각에 출력 한도를 다 써서 노트가 끊기거나 비면, 짧은 노트를 저장하지 않고 오류로 돌려 다시 부르게 한다."""
    inner = [reply("### 주제\n- 중간에 끊긴 노", stop="length"),  # 끊김
             reply(""),                                            # 빈 답
             reply("### 주제 (00:00~10:00)\n- 온전한 노트")]
    sent_budgets = []

    def answer(system, messages):
        if system == NOTE_SECTION_SYSTEM:
            return inner.pop(0)
        return script.pop(0) if script else reply("끝")  # 노트 파일이 없어 한 번 재촉받아도 끝낸다
    script =[reply("", call("transcript_sections")),
              reply("", call("note_section", "a", section=1)),
              reply("", call("note_section", "b", section=1)),
              reply("", call("note_section", "c", section=1)),
              reply("구간 1 노트를 만들었습니다.")]
    client = FakeClient([], default=answer)
    original = client.chat
    client.chat = lambda s, m, t=None, max_tokens=4096: sent_budgets.append(max_tokens) or original(s, m, t, max_tokens)
    events = []
    job = make_job(tmp_path, client)
    run_lecture(job, on_event=events.append)
    errors = [e.detail for e in events if e.kind == "tool_error"]
    assert len(errors) == 2 and "끊겼습니다" in errors[0] and "빈 노트" in errors[1]
    assert job.section_notes[1].endswith("온전한 노트")
    # 구간 노트는 생각까지 들어갈 넉넉한 한도로, 에이전트 턴도 4096 보다 크게
    assert 12000 in sent_budgets and max(sent_budgets) >= 16000


def merging(merge_replies):
    """구간 노트는 늘 성공하고, 합치기는 정해 둔 답을 차례로 낸다. 받은 합치기 요청도 기록한다."""
    asked = []

    def answer(system, messages):
        if system == NOTE_SECTION_SYSTEM:
            return reply("### 퍼셉트론 (00:00~10:00)\n- 개념 (p.1)\n- **강조** 시험에 나온다")
        if system == MERGE_SYSTEM:
            asked.append(messages[-1].text)
            return merge_replies.pop(0)
        raise AssertionError("에이전트 답은 이 시험에서 쓰지 않습니다")
    return FakeClient([], default=answer), asked


def test_merge_cut_off_twice_falls_back_to_joined_sections(tmp_path):
    client, asked = merging([reply("# 노트\n- 끊", stop="length"), reply("# 노트\n- 또 끊", stop="length")])
    job = make_job(tmp_path, client)
    job.transcript_sections({})
    job.note_section({"section": 1})
    job.note_section({"section": 2})
    out = job.merge_notes({})
    note = job.store.read_text("노트_fake.md")
    # 두 번째 부탁은 더 짧게 써 달라는 말을 덧붙이고, 그래도 끊기면 앱이 양식대로 이어 붙여 노트를 남긴다
    assert len(asked) == 2 and "6,000자" in asked[1] and "6,000자" not in asked[0]
    assert "이어 붙임" in out and job.written == {"노트_fake.md", "노트_fake.html"}
    for part in ("## 한눈에 요약", "## 개념 정리", "## 교수님 강조", "## 시간순 흐름", "- **강조** 시험에 나온다", "(p.1)"):
        assert part in note


def test_merge_cut_once_then_shorter_merge_is_saved(tmp_path):
    client, asked = merging([reply("# 노트\n- 끊", stop="length"), reply("# 시험 강의 노트\n\n## 한눈에 요약\n- 짧게")])
    job = make_job(tmp_path, client)
    job.transcript_sections({})
    job.note_section({"section": 1})
    job.note_section({"section": 2})
    assert "더 짧게" in job.merge_notes({})
    assert "- 짧게" in job.store.read_text("노트_fake.md")


def test_old_files_do_not_count_as_done(tmp_path):
    """폴더에 예전 노트·문제가 있어도 이번에 저장하지 않고 끝나면 '다 함'이 아니다."""
    client = dispatching([reply("", call("list_directory")), reply("이미 있습니다."), reply("그래도 끝냅니다.")])
    job = make_job(tmp_path, client)
    old_file(job, "노트_fake.md", "# 예전 노트")
    old_file(job, "문제_fake.json", "{}")
    res = run_lecture(job)
    assert res.status == "incomplete" and "에이전트가 저장하지 않고 끝냄" in res.error
    assert "이번 실행에서 아직" in client.seen[2][-1].text  # 한 번은 재촉받는다


def test_declined_note_stops_before_questions(tmp_path):
    """노트 덮어쓰기를 거절하면 그 실행을 멈춘다 — 문제 파일은 만들지도, 다시 묻지도 않는다."""
    client = dispatching([
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("save_questions", questions=[Q])),  # 불리면 안 되는 단계
        reply("끝"),
    ])
    asked = []
    job = make_job(tmp_path, client, confirm=lambda p: asked.append(p) or False)  # 덮어쓰기 질문에 '아니요'
    old_file(job, "노트_fake.md", "# 예전 노트")
    old_file(job, "노트_fake.html", "<p>예전 html</p>")
    old_file(job, "문제_fake.json", "{}")
    res = run_lecture(job)
    assert res.status == "incomplete" and "노트_fake.md: 덮어쓰지 않기로 해 저장하지 않음" in res.error
    assert "문제_fake.json: 노트를 덮어쓰지 않기로 해 여기서 멈춤" in res.error
    # md·html 한 묶음에 질문은 한 번, 거절하면 둘 다 쓰지 않는다. 문제 파일은 묻지 않았다
    assert asked == ["노트_fake.md"]
    assert job.written == set() and job.declined == {"노트_fake.md", "노트_fake.html"}
    assert job.store.read_text("노트_fake.md") == "# 예전 노트" and job.store.read_text("문제_fake.json") == "{}"
    assert job.store.read_text("노트_fake.html") == "<p>예전 html</p>"
    assert res.tool_calls == 4  # merge_notes 다음 save_questions 는 부르지 않음


def test_declined_questions_still_ends_normally(tmp_path):
    """문제 파일만 거절하면 노트는 저장되고 그대로 끝난다(멈춤은 노트 거절일 때만)."""
    client = dispatching([
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("save_questions", questions=[Q])),
        reply("문제는 덮어쓰지 못했습니다."),
    ])
    job = make_job(tmp_path, client)
    old_file(job, "문제_fake.json", "{}")
    res = run_lecture(job)
    assert res.status == "incomplete" and res.error == "문제_fake.json: 덮어쓰지 않기로 해 저장하지 않음"
    assert job.written == {"노트_fake.md", "노트_fake.html"}


def test_at_most_ten_questions(tmp_path):
    job = make_job(tmp_path, dispatching([]))
    with pytest.raises(ToolError, match="10개까지"):
        job.save_questions({"questions": [Q] * 12})
    assert job.failures == {}  # 도구를 직접 불렀으니 이유는 도구 목록을 거칠 때만 남는다
    run = next(t.run for t in job.tools() if t.spec.name == "save_questions")
    with pytest.raises(ToolError):
        run({"questions": [Q] * 11})
    assert "10개까지" in job.failures["문제_fake.json"]


def test_needs_audio_or_transcript(tmp_path):
    job = LectureJob("빈 강의", LocalFolderStore(tmp_path / "빈"), dispatching([]), Settings())
    with pytest.raises(ValueError, match="전사.txt"):
        run_lecture(job)


def test_scanned_pdf_hides_the_pdf_tool_and_says_why(tmp_path):
    """글자가 없는 PDF(스캔본)면 PDF 읽기 도구를 보여 주지 않고, 작업 안내에 대조를 생략한다고 적는다."""
    pdfium = pytest.importorskip("pypdfium2")
    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 150)
    scanned = tmp_path / "스캔본.pdf"
    doc.save(str(scanned))
    job = make_job(tmp_path, dispatching([]))
    job.pdf = scanned
    assert "read_pdf" not in {t.spec.name for t in job.tools()}
    assert "스캔본" in job.pdf_status() and "쪽수 대조를 생략" in job.goal()
