import struct
from pathlib import Path

import pytest

from lecture_note_agent.pdf import MAX_PIXELS, PdfDoc, PdfError, fit_scale, match_pages, render_page_png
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


def test_page_image_pixel_budget():
    # 보통 슬라이드는 폭 그대로
    assert fit_scale(960, 540, 680) == pytest.approx(680 / 960)
    # 폭 1pt·높이 14400pt 같은 아주 긴 쪽은 화소 상한 안으로 줄인다
    s = fit_scale(1, 14400, 680)
    assert 1 * 14400 * s * s <= MAX_PIXELS * 1.0001
    with pytest.raises(PdfError):
        fit_scale(0, 100, 680)


def test_render_tall_page_stays_under_budget(tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    doc = pdfium.PdfDocument.new()
    doc.new_page(20, 5000)  # 폭의 250배 길이 — 폭 680 으로 그리면 1억 화소가 넘을 쪽
    path = tmp_path / "긴쪽.pdf"
    doc.save(str(path))
    png = render_page_png(path, 1, width=680, max_pixels=20_000)  # 상한을 작게 줘서 빨리 돈다
    w, h = struct.unpack(">II", png[16:24])  # IHDR 의 폭·높이
    assert w * h <= 20_000 * 1.05 and h > w
