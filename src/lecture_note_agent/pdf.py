"""강의 PDF 읽기 — 쪽별 글자와, 전사 구간에 맞는 쪽 찾기.

예외 상황
- 암호 걸린 PDF / 깨진 PDF → PdfError.
- 스캔본(글자 없음) → 쪽은 있되 글자가 비어 has_text=False. OCR 은 범위 밖이라 대조를 생략한다.
- 쪽 찾기는 형태소 분석기 없이 한글·영문 2글자 묶음(bigram) 겹침에 드문 글자 묶음 가중치를 준다.
  강의 용어(MCP, 에이전트 등)가 겹치면 잘 맞고, 의존성이 없다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_WORDISH = re.compile(r"[0-9A-Za-z가-힣]+")


class PdfError(Exception):
    pass


@dataclass(frozen=True)
class PdfDoc:
    path: Path
    pages: tuple[str, ...]  # pages[0] = 1쪽

    @property
    def count(self) -> int:
        return len(self.pages)

    @property
    def has_text(self) -> bool:
        return sum(len(p.strip()) for p in self.pages) >= 20 * max(1, self.count) // 4

    def page(self, number: int) -> str:
        return self.pages[number - 1] if 1 <= number <= self.count else ""

    def outline(self, width: int = 60) -> str:
        """쪽마다 첫 줄(대개 슬라이드 제목)만 — LLM 이 어떤 쪽을 읽을지 고르는 목차."""
        rows = []
        for i, text in enumerate(self.pages, start=1):
            first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "(글자 없음)")
            rows.append(f"p.{i}: {first[:width]}")
        return "\n".join(rows)


def load_pdf(path: Path) -> PdfDoc:
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:
        raise PdfError(f"PDF 를 열 수 없습니다(암호가 걸렸거나 깨진 파일): {path.name}") from e
    try:
        pages = []
        for page in doc:
            tp = page.get_textpage()
            pages.append(_clean(tp.get_text_range()))
            tp.close()
            page.close()
        return PdfDoc(path, tuple(pages))
    finally:
        doc.close()


def render_page_png(path: Path, number: int, width: int = 360) -> bytes:
    """노트 화면 오른쪽 'PDF 대조' 칸의 쪽 그림."""
    import io

    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(path))
    try:
        page = doc[number - 1]
        scale = width / page.get_width()
        img = page.render(scale=scale).to_pil()
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    finally:
        doc.close()


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _grams(text: str) -> Counter[str]:
    grams: Counter[str] = Counter()
    for w in _WORDISH.findall(text.lower()):
        if len(w) == 1:
            continue
        grams.update(w[i:i + 2] for i in range(len(w) - 1))
    return grams


def match_pages(doc: PdfDoc, text: str, k: int = 3, min_score: float = 0.02) -> list[int]:
    """전사 구간과 가장 비슷한 쪽 번호 k 개(점수 높은 순). 맞는 쪽이 없으면 빈 목록."""
    if not doc.has_text:
        return []
    page_grams = [_grams(p) for p in doc.pages]
    df: Counter[str] = Counter()
    for g in page_grams:
        df.update(g.keys())
    n = len(page_grams)
    idf = {g: math.log((n + 1) / (c + 0.5)) for g, c in df.items()}
    query = _grams(text)
    scored = []
    for i, g in enumerate(page_grams, start=1):
        if not g:
            continue
        overlap = sum(min(cnt, g[t]) * idf.get(t, 0) for t, cnt in query.items() if t in g)
        norm = math.sqrt(sum(idf.get(t, 0) * c for t, c in g.items()) or 1)
        scored.append((overlap / norm / max(1, len(query)) * 10, i))
    scored.sort(reverse=True)
    return [i for s, i in scored[:k] if s >= min_score]
