from pathlib import Path

from lecture_note_agent.pdf import PdfDoc, match_pages
from lecture_note_agent.stt import drop_repeats
from lecture_note_agent.transcript import Segment, clock, parse_text, split_sections, to_text


def _segs(n, step=60):
    return [Segment(i * step, i * step + step - 1, f"문장 {i}") for i in range(n)]


def test_clock():
    assert clock(65) == "01:05" and clock(3725) == "1:02:05"


def test_text_roundtrip():
    segs = _segs(3)
    back = parse_text(to_text(segs, header="원본: a.m4a"))
    assert [s.start for s in back] == [0, 60, 120] and back[1].text == "문장 1"


def test_sections_by_time_and_short_tail_merged():
    secs = split_sections(_segs(22))  # 0~21분
    assert [s.index for s in secs] == [1, 2]  # 마지막 2분짜리는 앞에 붙는다
    assert secs[1].end == 21 * 60 + 59
    assert split_sections([]) == []


def test_drop_repeats():
    same = [Segment(i, i + 1, "감사합니다") for i in range(5)]
    assert len(drop_repeats(same)) == 2


def test_match_pages_prefers_overlapping_terms():
    doc = PdfDoc(Path("x.pdf"), ("에이전트 기초\nLLM 이 도구를 고른다", "MCP 권한 최소화\n파일 삭제 막기", "기말 안내"))
    assert match_pages(doc, "MCP 를 붙일 때 권한은 최소화해야 합니다", k=1) == [2]
    assert match_pages(PdfDoc(Path("s.pdf"), ("", "")), "아무 말") == []
