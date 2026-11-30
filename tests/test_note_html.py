"""html 노트(노트_<모델>.html) 시험 — 가짜 LLM 으로 노트를 만들고 파일 내용을 본다."""

import re

import pytest
from fakes import FakeClient, call, reply

from lecture_note_agent.agent.lecture import LectureJob, run_lecture
from lecture_note_agent.agent.loop import ToolError
from lecture_note_agent.agent.prompts import MERGE_SYSTEM, NOTE_SECTION_SYSTEM
from lecture_note_agent.note_html import parse_note, render_note_html
from lecture_note_agent.settings import Settings
from lecture_note_agent.store import LocalFolderStore
from lecture_note_agent.transcript import parse_text, split_sections

EVIL = '<script>alert("x")</script>'
TRANSCRIPT = ("# 시험\n[00:00] 신경망 소개\n[05:00] 퍼셉트론은 중요합니다 시험에 나옵니다\n"
              f"[10:50] 역전파 {EVIL}\n[15:00] 기울기\n")
SECTION_NOTE = ("### 신경망 기초 (00:00~10:50)\n#### 퍼셉트론\n- 퍼셉트론은 입력에 가중치를 곱해 더한다. (p.1) [05:00]\n"
                "- **강조** 퍼셉트론은 시험에 나온다 [05:00]\n- 강의에서 한 말: \"퍼셉트론은 중요합니다\" [05:00]\n"
                "- 예시: 스팸 거르기 [00:00]")
MERGED = (f"# 시험 강의 노트\n\n## 한눈에 요약\n- 신경망 **기초** {EVIL}\n\n## 개념 정리\n### 퍼셉트론\n"
          "- 퍼셉트론은 입력에 가중치를 곱해 더한다. (p.1) [05:00]\n"
          f"- 녹음에서만 나온 설명 {EVIL} (p.-) [10:50]\n"
          "- **강조** 퍼셉트론은 시험에 나온다 [05:00]\n"
          "- 강의에서 한 말: \"퍼셉트론은 중요합니다\" [05:00]\n- 예시: 스팸 거르기 [00:00]\n"
          "### 역전파\n- 기울기를 뒤로 전달한다 (p.2) [15:00]\n- 예시: 산 내려가기 [99:59]\n\n"
          "## 교수님 강조\n- 퍼셉트론은 시험에 나온다\n\n## 시간순 흐름\n- 00:00~10:50 신경망 기초\n- 10:50~15:05 역전파\n")
Q = [{"type": "객관식", "question": f"퍼셉트론은? {EVIL}", "choices": ["가중합", "정렬"], "answer": "가중합",
      "rubric": "- 가중합 언급\n- 입력·가중치", "pages": [1]},
     {"type": "서술형", "question": "역전파를 설명하라", "answer": "기울기를 뒤로", "rubric": "기울기"}]


def dispatching(agent_replies):
    script = list(agent_replies)

    def answer(system, messages):
        if system == NOTE_SECTION_SYSTEM:
            return reply(SECTION_NOTE)
        if system == MERGE_SYSTEM:
            return reply(MERGED)
        return script.pop(0) if script else reply("끝")
    return FakeClient([], default=answer)


def make_job(tmp_path, client, confirm=lambda p: False):
    store = LocalFolderStore(tmp_path / "시험", confirm_overwrite=confirm)
    store.write_text("전사.txt", TRANSCRIPT)
    return LectureJob("시험", store, client, Settings())


def full_run(tmp_path, questions=Q):
    client = dispatching([
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("save_questions", questions=questions)),
        reply("노트와 문제를 저장했습니다."),
    ])
    job = make_job(tmp_path, client)
    return job, run_lecture(job)


def sample_html(pdf=True):
    segs = parse_text(TRANSCRIPT)
    sections = split_sections(segs, target_sec=600, min_last_sec=60)
    return render_note_html(
        title=f"시험 {EVIL}", model_label="가짜 모델", file_name="노트_fake.html", note_md=MERGED,
        sections=sections, section_notes={s.index: SECTION_NOTE for s in sections},
        section_pages={1: [1, 2]}, segments=segs, questions=Q,
        pdf_name="강의.pdf" if pdf else "", pdf_pages=12 if pdf else 0)


def test_html_is_written_next_to_md_and_gets_the_questions(tmp_path):
    job, res = full_run(tmp_path)
    assert res.status == "done", res.error
    assert job.written == {"노트_fake.md", "노트_fake.html", "문제_fake.json"}
    page = job.store.read_text("노트_fake.html")
    assert page.startswith("<!doctype html>") and "퍼셉트론은 입력에 가중치를 곱해 더한다." in page
    # 문제를 저장하면 같은 실행에서 쓴 html 에 문제를 넣는다(덮어쓰기를 다시 묻지 않음)
    assert "역전파를 설명하라" in page and "정답·채점 기준 보기" in page


def test_save_questions_reports_counts_the_app_computed(tmp_path):
    job, _ = full_run(tmp_path)
    assert job.questions[0]["type"] == "객관식"
    out = job.save_questions({"questions": Q * 5})
    assert "문제 10개: 객관식 5 · 단답형 0 · 서술형 5" in out
    with pytest.raises(ToolError, match="10개까지"):
        job.save_questions({"questions": Q * 5 + Q[:1]})


def test_html_is_self_contained():
    page = sample_html()
    assert not re.search(r"""(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""", page, re.I)
    assert "<link" not in page and "@import" not in page and "url(" not in page
    assert "@font-face" not in page
    assert len(re.findall(r"<script", page)) == 1 and "<script src" not in page  # 이 파일 안 짧은 스크립트 하나뿐


def test_transcript_per_section_and_answers_are_folded():
    page = sample_html()
    flow = page[page.index('id="s-3"'):page.index('id="s-4"')]
    assert re.findall(r'<details id="(f-\d)"><summary>받아쓰기 보기 \(', flow) == ["f-1", "f-2"]
    quiz = page[page.index('id="s-4"'):page.index('id="s-5"')]
    assert re.findall(r'<details id="(a-\d)"><summary>정답·채점 기준 보기</summary>', quiz) == ["a-1", "a-2"]
    assert "<details open" not in page  # 처음에는 모두 접힘
    full = page[page.index('id="s-5"'):]
    assert '<details id="tx"><summary>받아쓰기 전문 보기 (4줄)</summary>' in full


def test_time_links_point_to_anchors_in_the_file():
    page = sample_html()
    ids = set(re.findall(r'id="([^"]+)"', page))
    targets = re.findall(r'href="#([^"]*)"', page)
    assert targets and all(t in ids for t in targets), [t for t in targets if t not in ids]
    # 개념 정리의 [05:00] 은 그 시각의 받아쓰기 줄로, 받아쓰기에 없는 [99:59] 는 마지막 줄로
    assert 'href="#t-1">받아쓰기 05:00</a>' in page and 'href="#t-3">받아쓰기 15:00</a>' in page


def test_questions_are_hidden_when_printing():
    page = sample_html()
    assert '<section id="s-4" class="quiz">' in page
    print_css = re.search(r"@media print\{(.*)\}", page).group(1)
    assert ".nt .quiz,.nt .txall{display:none!important}" in print_css
    # 접어 둔 받아쓰기 원문도 인쇄에 넣지 않는다(펼쳐 두었어도)
    assert ".nt details{display:none!important}" in print_css and "details{display:block}" not in print_css
    # 받아쓰기 전문 절은 제목만 남지 않게 절 전체를 숨긴다
    assert 'class="txall"' in page


def test_audio_only_lines_look_like_normal_lines():
    """녹음만 근거 문장은 보통 문장과 같은 모양이고 오른쪽 칸에 작은 호박색 글자만 — 상자는 ★ 강조에만."""
    page = sample_html()
    li = re.search(r"<li[^>]*>(?:(?!</li>).)*녹음에서만 나온 설명(?:(?!</li>).)*</li>", page).group()
    assert li.startswith("<li><span>") and 'class="tg"><span class="am">! 녹음만 근거</span>' in li
    assert li.count("녹음만 근거") == 1 and "(p.-)" not in li  # 모델이 남긴 빈 쪽수 표시는 지운다
    star = re.search(r"<li[^>]*>(?:(?!</li>).)*★ 강조(?:(?!</li>).)*</li>", page).group()
    assert star.startswith('<li class="star">') and "녹음만 근거" not in star
    assert re.findall(r'<li class="(\w+)"', page) == ["star"]  # callout 은 강조 한 줄뿐
    # 쪽수가 있는 줄은 쪽수와 「PDF 확인」, 인용·예시는 녹음만 근거로 세지 않는다
    assert "<i>p.1</i> · <span class=\"okc\">PDF 확인</span>" in page
    assert page.count('<span class="am">! 녹음만 근거</span>') == 1
    assert '<div class="qt"><span class="lb">강의에서 한 말 (받아쓰기 원문)</span><p>“퍼셉트론은 중요합니다”</p>' in page
    css = re.search(r"<style>(.*)</style>", page, re.S).group(1)
    assert "li.only" not in css and ".nt .tg .am{color:var(--am);font-weight:700}" in css
    # PDF 없이 만든 노트는 녹음만 근거를 붙이지 않는다
    assert '<span class="am">' not in sample_html(pdf=False)


def test_untrusted_text_is_escaped():
    page = sample_html()
    assert EVIL not in page and page.count("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;") >= 5
    assert "<title>시험 &lt;script&gt;" in page


def test_parse_note_kinds():
    p = parse_note(MERGED)
    assert [t.title for t in p.topics] == ["퍼셉트론", "역전파"]
    assert [i.kind for i in p.topics[0].items] == ["plain", "plain", "star", "quote", "example"]
    first = p.topics[0].items[0]
    assert first.pages == ["p.1"] and first.times == [300] and "(p.1)" not in first.text and "[05:00]" not in first.text


def test_declining_note_writes_neither_file_and_stops(tmp_path):
    asked = []
    client = dispatching([
        reply("", call("transcript_sections")),
        reply("", call("note_section", "a", section=1), call("note_section", "b", section=2)),
        reply("", call("merge_notes")),
        reply("", call("save_questions", questions=Q)),
    ])
    job = make_job(tmp_path, client, confirm=lambda p: asked.append(p) or False)
    (job.store.root / "노트_fake.html").write_text("옛 html", encoding="utf-8")  # html 만 남아 있어도 묻는다
    res = run_lecture(job)
    assert asked == ["노트_fake.html"] and res.status == "incomplete" and res.tool_calls == 4
    assert not job.store.exists("노트_fake.md") and job.store.read_text("노트_fake.html") == "옛 html"
    assert not job.store.exists("문제_fake.json")
