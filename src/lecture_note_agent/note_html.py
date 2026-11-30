"""html 노트 — 강의 폴더에 노트_<모델>.md 와 나란히 저장하는 노트_<모델>.html 한 장.

브라우저로 열어 읽고 인쇄하는 노트다. 외부 글꼴·스크립트·그림 없이 파일 하나로 열린다.
앱이 이미 가진 것만으로 만든다: 합친 노트(md) · 구간 노트 · 받아쓰기 줄(시각) · 예상 문제 · PDF 정보.
모델이 쓴 글과 받아쓰기는 믿을 수 없는 글이므로 하나도 빠짐없이 escape 를 거친다.

순서: 머리 → 한눈에 요약 → 개념 정리(설명 문장 · 강의에서 한 말 · 예시 · 쪽수·확인 · 받아쓰기 시각)
→ 시간순 흐름(구간마다 받아쓰기 접기) → 예상 문제(정답·채점 기준 접기, 인쇄하면 숨김) → 받아쓰기 전문(접기).

개념 정리 줄의 표시(docs/design.md 5.4)
- (p.N) 은 오른쪽 칸의 쪽수와 「PDF 확인」, [mm:ss] 는 이 파일 안 받아쓰기 줄로 가는 링크.
- '**강조**' 로 시작하는 줄만 ★ 강조 상자(흰 왼쪽 줄 + 어두운 면)로 그린다.
- PDF 를 넣고 만든 노트에서 쪽수가 없는 보통 문장은 글 모양을 그대로 두고 오른쪽에 작은 호박색 「녹음만 근거」만 적는다.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

from .transcript import Section, Segment, clock

# 노트의 쪽수 표시: (p.12) · (p.3, p.5) · (p.3~5)
PAGE_REF = re.compile(r"\(\s*p\.\s*\d+(?:\s*[,~\-–·]\s*(?:p\.\s*)?\d+)*\s*\)")
# 받아쓰기 시각: [12:40] · [1:02:03]
TIME_REF = re.compile(r"\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]")
# 모델이 쪽수 자리에 남기는 빈 표시 '(p.-)' · '(p.?)' · '(p.? 없음)' — 쪽수가 아니므로 지운다
NO_PAGE = re.compile(r"\s*\(\s*p\.\s*[-–—?]*\s*(?:없음)?\s*\)")
QUOTE = re.compile(r"^강의에서 한 말\s*[:：]\s*")
EXAMPLE = re.compile(r"^예시\s*[:：]\s*")
STAR = re.compile(r"^\*\*강조\*\*\s*[:：]?\s*")
_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$")
_RANGE = re.compile(r"\s*\(\s*\d{1,2}:\d{2}(?::\d{2})?\s*[~\-–]\s*\d{1,2}:\d{2}(?::\d{2})?\s*\)\s*$")
_FLOW = re.compile(r"^\s*\d{1,2}:\d{2}(?::\d{2})?\s*[~\-–]\s*\d{1,2}:\d{2}(?::\d{2})?\s*")


def line_kind(text: str) -> str:
    """개념 정리 한 줄의 종류: quote(강의에서 한 말) · example(예시) · star(★ 강조) · plain(설명 문장)."""
    t = text.strip()
    if QUOTE.match(t):
        return "quote"
    if EXAMPLE.match(t):
        return "example"
    if STAR.match(t):
        return "star"
    return "plain"


def ref_seconds(m: re.Match[str]) -> int:
    a, b, c = m.groups()
    return int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)


@dataclass
class Item:
    kind: str
    text: str                 # 쪽수·시각 표시를 뺀 글(마크다운 굵게는 남김)
    pages: list[str] = field(default_factory=list)  # 'p.3' · 'p.3~5'
    times: list[int] = field(default_factory=list)  # 초


@dataclass
class Topic:
    title: str
    items: list[Item] = field(default_factory=list)


@dataclass
class Parsed:
    summary: list[str] = field(default_factory=list)
    topics: list[Topic] = field(default_factory=list)
    emphasis: list[str] = field(default_factory=list)
    flow: list[str] = field(default_factory=list)


def _item(text: str) -> Item:
    kind = line_kind(text)
    pages = [re.sub(r"\s+", "", m.group()[1:-1]) for m in PAGE_REF.finditer(text)]
    times = [ref_seconds(m) for m in TIME_REF.finditer(text)]
    body = TIME_REF.sub("", PAGE_REF.sub("", NO_PAGE.sub("", text)))
    body = {"quote": QUOTE, "example": EXAMPLE, "star": STAR}.get(kind, re.compile("^")).sub("", body.strip())
    return Item(kind, re.sub(r"\s{2,}", " ", body).strip(), pages, times)


def parse_note(md: str) -> Parsed:
    out = Parsed()
    section = ""
    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.startswith(">"):
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if line.startswith("# "):
            continue
        head = re.match(r"^#{3,6}\s+(.*)$", line)
        bullet = _BULLET.match(line)
        text = bullet.group(1).strip() if bullet else line.strip()
        if section == "개념 정리":
            if head:
                out.topics.append(Topic(_RANGE.sub("", head.group(1)).strip() or "정리"))
            else:
                if not out.topics:
                    out.topics.append(Topic("정리"))
                out.topics[-1].items.append(_item(text))
        elif head:
            continue
        elif section == "한눈에 요약":
            out.summary.append(text)
        elif section == "교수님 강조":
            if "강조한 부분 없음" not in text:
                out.emphasis.append(STAR.sub("", text))
        elif section == "시간순 흐름":
            out.flow.append(text)
    out.topics = [t for t in out.topics if t.items]
    return out


# ── 그리기 ───────────────────────────────────────────────────────
def _inline(text: str) -> str:
    """믿을 수 없는 글 → html. 먼저 escape 하고, 그 뒤에 굵게·코드 표시만 태그로 바꾼다."""
    h = escape(text)
    h = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", h)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", h)


class _Transcript:
    """받아쓰기 줄과 그 닻(id). 시각 링크는 언제나 이 파일 안에 있는 닻을 가리킨다."""

    def __init__(self, segments: Sequence[Segment]):
        self.segs = [s for s in segments if s.text.strip()]
        self.starts = [s.start for s in self.segs]
        self.topic: dict[int, int] = {}  # 줄 번호 → 그 줄을 인용한 개념 정리 번호(처음 것)

    def line_at(self, sec: int) -> int | None:
        if not self.segs:
            return None
        return max(0, bisect.bisect_right(self.starts, sec) - 1)

    def link(self, sec: int, prefix: str = "받아쓰기 ") -> str:
        i = self.line_at(sec)
        if i is None:
            return ""
        return f'<a class="ts" href="#t-{i}">{prefix}{clock(self.segs[i].start)}</a>'


def _tag_cell(item: Item, tr: _Transcript, has_pdf: bool) -> str:
    """오른쪽 칸: 쪽수·확인 상태(또는 녹음만 근거) + 받아쓰기 시각 링크."""
    parts = []
    if item.pages:
        state = "" if item.kind == "star" else ' · <span class="okc">PDF 확인</span>'
        parts.append(f"<i>{escape(', '.join(item.pages))}</i>{state}")
    elif has_pdf and item.kind == "plain":
        parts.append('<span class="am">! 녹음만 근거</span>')
    links = [tr.link(s) for s in item.times[:2]]
    links = [x for x in links if x]
    head = "".join(parts)
    return f'<span class="tg">{head}{"<br>" if head and links else ""}{"<br>".join(links)}</span>'


def _topic_html(n: int, topic: Topic, tr: _Transcript, has_pdf: bool) -> str:
    lines = [i for i in topic.items if i.kind in ("plain", "star")]
    quotes = [i for i in topic.items if i.kind == "quote"]
    examples = [i for i in topic.items if i.kind == "example"]
    ok = sum(1 for i in lines if i.pages)
    star = sum(1 for i in lines if i.kind == "star")
    only = sum(1 for i in lines if i.kind == "plain" and not i.pages) if has_pdf else 0
    small = " · ".join(x for x in (f"확인 {ok}" if ok else "", f"강조 {star}" if star else "",
                                   f"녹음만 근거 {only}" if only else "") if x)
    out = [f'<h3 id="c-{n}">{n}. {_inline(topic.title)}{f" <small>{small}</small>" if small else ""}</h3>']
    if lines:
        rows = []
        for i in lines:
            text = (f"<em>★ 강조</em>{_inline(i.text)}" if i.kind == "star" else _inline(i.text))
            rows.append(f'<li{" class=\"star\"" if i.kind == "star" else ""}><span>{text}</span>'
                        f"{_tag_cell(i, tr, has_pdf)}</li>")
        out.append(f'<ul class="sl">{"".join(rows)}</ul>')
    for q in quotes:
        said = q.text.strip().strip('"“”')
        cite = [x for x in (tr.link(q.times[0]) if q.times else "",
                            f"교재 {escape(', '.join(q.pages))}" if q.pages else "") if x]
        out.append(f'<div class="qt"><span class="lb">강의에서 한 말 (받아쓰기 원문)</span><p>“{_inline(said)}”</p>'
                   f'{f"<cite>{" · ".join(cite)}</cite>" if cite else ""}</div>')
    for e in examples:
        link = tr.link(e.times[0]) if e.times else ""
        out.append(f'<div class="ex"><div><span class="lb">강의에서 나온 예시</span><p>{_inline(e.text)}</p></div>'
                   f'<div class="tg"><span class="t3">{"교재 " + escape(", ".join(e.pages)) if e.pages else "녹음 예시"}'
                   f'</span>{"<br>" + link if link else ""}</div></div>')
    return "".join(out)


def _tx_rows(tr: _Transcript, idx: Sequence[int], anchors: bool) -> str:
    """받아쓰기 줄들. anchors=True(전문)면 줄마다 닻을 달고 시각은 이어지는 개념 정리로,
    False(구간 접기)면 시각을 누르면 전문의 그 줄로 간다."""
    rows = []
    for i in idx:
        s = tr.segs[i]
        k = tr.topic.get(i)
        if anchors:
            t = (f'<a class="ts" href="#c-{k}">{clock(s.start)}</a>' if k
                 else f'<span class="tm2">{clock(s.start)}</span>')
            rows.append(f'<div id="t-{i}">{t}<span>{escape(s.text.strip())}</span>'
                        f'<span class="bk">{f"개념 {k}" if k else ""}</span></div>')
        else:
            rows.append(f'<div><a class="ts" href="#t-{i}">{clock(s.start)}</a><span>{escape(s.text.strip())}</span>'
                        f'<span class="bk">{f"개념 {k}" if k else ""}</span></div>')
    return "".join(rows)


def _pages_label(pages: Sequence[int]) -> str:
    return " · ".join(f"p.{p}" for p in sorted(set(pages)))


def _flow_html(sections: Sequence[Section], section_notes: dict[int, str], section_pages: dict[int, list[int]],
               flow: list[str], tr: _Transcript, topic_times: list[list[int]]) -> str:
    owner: dict[int, list[int]] = {}  # 구간 → 그 구간의 받아쓰기 줄 번호
    starts = [s.start for s in sections]
    for i, st in enumerate(tr.starts):
        owner.setdefault(max(0, bisect.bisect_right(starts, st) - 1), []).append(i)
    rows = []
    for j, sec in enumerate(sections):
        note = section_notes.get(sec.index, "")
        head = next((ln.lstrip("#").strip() for ln in note.splitlines() if ln.startswith("### ")), "")
        title = _RANGE.sub("", head).strip()
        desc = _FLOW.sub("", flow[j]).strip() if len(flow) == len(sections) else ""
        if not title:
            title, desc = desc or sec.label, ""
        if desc == title:
            desc = ""
        nxt = sections[j + 1].start if j + 1 < len(sections) else float("inf")
        topics = [str(k) for k, times in enumerate(topic_times, start=1) if any(sec.start <= t < nxt for t in times)]
        if topics:
            desc = f"{desc} → 개념 정리 {', '.join(topics)}".strip()
        lines = owner.get(j, [])
        fold = (f'<details id="f-{j + 1}"><summary>받아쓰기 보기 ({len(lines)}줄)</summary><div class="tx">'
                f"{_tx_rows(tr, lines, anchors=False)}</div></details>") if lines else ""
        rows.append(f'<div class="tr"><div class="tm">{clock(sec.start)} – {clock(sec.end)}</div><i class="mk"></i>'
                    f'<div><b class="tt">{_inline(title)}</b>{f"<span class=\"d\">{_inline(desc)}</span>" if desc else ""}'
                    f'{fold}</div><div class="pp">{_pages_label(section_pages.get(sec.index, []))}</div></div>')
    return f'<div class="tl">{"".join(rows)}</div>'


def _rubric_rows(rubric: str) -> str:
    parts = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", p).strip() for p in re.split(r"\n+", rubric)]
    return "".join(f"<li>{escape(p)}</li>" for p in parts if p)


def _questions_html(questions: Sequence[dict[str, Any]]) -> str:
    cards = []
    for n, q in enumerate(questions, start=1):
        src = [escape(str(q.get("type") or ""))]
        pages = [p for p in q.get("pages") or [] if isinstance(p, int)]
        if pages:
            src.append(_pages_label(pages))
        choices = "".join(f"<li>{escape(str(c))}</li>" for c in q.get("choices") or [])
        cards.append(
            f'<div class="q"><div class="qh"><span class="qn">Q{n}</span><span class="qtt">{escape(str(q.get("question") or ""))}'
            f'</span></div><div class="qs">{" · ".join(x for x in src if x)}</div>'
            f'{f"<ol class=\"ch\">{choices}</ol>" if choices else ""}'
            f'<details id="a-{n}"><summary>정답·채점 기준 보기</summary><div class="ans"><span class="l">정답</span>'
            f'{escape(str(q.get("answer") or ""))}</div><ul class="rub">{_rubric_rows(str(q.get("rubric") or ""))}</ul>'
            "</details></div>")
    return "".join(cards)


def render_note_html(*, title: str, model_label: str, file_name: str, note_md: str,
                     sections: Sequence[Section] = (), section_notes: dict[int, str] | None = None,
                     section_pages: dict[int, list[int]] | None = None, segments: Sequence[Segment] = (),
                     questions: Sequence[dict[str, Any]] = (), pdf_name: str = "", pdf_pages: int = 0,
                     pdf_text_pages: int = 0, audio_name: str = "") -> str:
    """노트 한 편을 html 한 장으로. 글은 모두 escape 하고, 시각 링크는 이 파일의 받아쓰기 닻만 가리킨다."""
    p = parse_note(note_md)
    has_pdf = bool(pdf_name)
    tr = _Transcript(segments)
    # 강조를 개념 정리 안에 두지 않은 노트(교수님 강조 절에만 모음)는 그 강조를 따로 한 주제로 모은다
    if p.emphasis and not any(i.kind == "star" for t in p.topics for i in t.items):
        p.topics.append(Topic("강의에서 강조한 것", [_item("**강조** " + e) for e in p.emphasis]))
    topic_times = [[s for i in t.items for s in i.times] for t in p.topics]
    for k, times in enumerate(topic_times, start=1):
        for s in times:
            i = tr.line_at(s)
            if i is not None:
                tr.topic.setdefault(i, k)

    lines = [i for t in p.topics for i in t.items if i.kind in ("plain", "star")]
    n_ok = sum(1 for i in lines if i.pages)
    n_star = sum(1 for i in lines if i.kind == "star")
    n_only = sum(1 for i in lines if i.kind == "plain" and not i.pages) if has_pdf else 0
    n_quote = sum(1 for t in p.topics for i in t.items if i.kind == "quote")
    length = f" ({clock(tr.segs[-1].end)})" if tr.segs else ""
    sub = [f"<b>모델</b> {escape(model_label)}", f"<b>녹음</b> {escape(audio_name or '전사.txt')}{length}",
           f"<b>PDF</b> {escape(pdf_name)} ({pdf_pages}쪽"
           + (f" · 글자 있는 쪽 {pdf_text_pages}쪽)" if 0 < pdf_text_pages < pdf_pages else ")")
           if has_pdf else "<b>PDF</b> 없음 — 쪽수 대조 생략"]
    stat = [(len(lines), "노트 문장"), (n_ok, "PDF 쪽수로 확인"), (n_star, "강의에서 강조"),
            (n_only if has_pdf else "—", "녹음만 근거 — 직접 확인" if has_pdf else "PDF 없이 만듦"),
            (len(tr.segs), "받아쓰기 줄")]
    how = ("문장 오른쪽 <b>p.12</b>는 강의 PDF 12쪽에서 같은 내용을 확인했다는 뜻이에요. "
           "오른쪽에 <b>녹음만 근거</b>라고 적힌 문장은 PDF에서 찾지 못하고 녹음에서만 나온 문장이라 직접 확인해 주세요. "
           if has_pdf else "PDF 없이 만든 노트라 쪽수 대조가 없어요. ")
    how += "문장 아래 <b>받아쓰기 시각</b>을 누르면 그 말을 한 대목의 받아쓰기 원문으로 이동해요."

    summary = "".join(f"<li>{_inline(TIME_REF.sub('', s).strip())}</li>" for s in p.summary)
    concepts = "".join(_topic_html(n, t, tr, has_pdf) for n, t in enumerate(p.topics, start=1))
    flow = _flow_html(sections, section_notes or {}, section_pages or {}, p.flow, tr, topic_times) if sections else ""
    qs = _questions_html(questions)
    full = (f'<details id="tx"><summary>받아쓰기 전문 보기 ({len(tr.segs)}줄)</summary><div class="tx">'
            f"{_tx_rows(tr, range(len(tr.segs)), anchors=True)}</div></details>") if tr.segs else \
        '<div class="lead">받아쓰기 줄이 없어요.</div>'

    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} 노트</title>
<style>{_CSS}</style></head>
<body class="nt"><div class="wrap">
<div class="eb">LECTURENOTE AGENT · 노트</div>
<h1>{escape(title)} 노트</h1>
<div class="sub">{" · ".join(sub)}</div>
<div class="stat">{"".join(f"<div><b>{v}</b><span>{escape(k)}</span></div>" for v, k in stat)}</div>
<div class="easy"><b>읽는 법</b> — {how}</div>
<div class="toc"><a href="#s-1"><em>1</em>한눈에 요약</a><a href="#s-2"><em>2</em>개념 정리</a><a href="#s-3"><em>3</em>시간순 흐름</a><a href="#s-4"><em>4</em>예상 문제</a><a href="#s-5"><em>5</em>받아쓰기 전문</a></div>
<section id="s-1"><h2>한눈에 요약</h2>{f'<ul class="sum">{summary}</ul>' if summary else '<div class="lead">요약이 없어요.</div>'}</section>
<section id="s-2"><h2>개념 정리 <small>주제 {len(p.topics)}개 · 문장 {len(lines)}개 · 강의에서 한 말 {n_quote}개</small></h2>
<div class="lead">문장마다 오른쪽에 PDF 쪽수·확인 상태·받아쓰기 시각이 붙어 있어요. 주제마다 강의에서 한 말과 예시를 함께 적었어요.</div>
{concepts}</section>
<section id="s-3"><h2>시간순 흐름 <small>녹음 순서대로 · 구간마다 받아쓰기를 펼쳐 볼 수 있어요</small></h2>
<div class="lead">강의가 어떤 순서로 흘렀는지, 녹음의 어느 구간인지 보여요. 「받아쓰기 보기」를 누르면 그 구간에서 한 말 그대로 나와요.</div>
{flow}</section>
<section id="s-4" class="quiz"><h2>예상 문제 <small>{len(questions)}문제 · 정답은 접혀 있어요</small></h2>
<div class="lead">{"먼저 풀어 보고, 아래 단추로 정답과 채점 기준을 열어 맞춰 보세요." if questions else "예상 문제는 아직 없어요."}</div>
{qs}</section>
<section id="s-5" class="txall"><h2>받아쓰기 전문 <small>녹음을 글로 옮긴 원문 · 총 {len(tr.segs)}줄</small></h2>
<div class="lead">녹음을 글로 옮긴 그대로예요. 노트 문장의 「받아쓰기 시각」을 누르면 여기로 와요.</div>
{full}</section>
<div class="end">LectureNote Agent가 만든 노트 · {escape(file_name)} · 강의 폴더 안에 저장됨</div>
</div>
<script>{_JS}</script>
</body></html>
"""


# 이 파일 안 닻으로 갈 때 접힌 받아쓰기를 펼친다(Chromium 은 스스로 펼치지만 다른 브라우저도 같게).
# 접기마다 id 가 있어(#f-구간 · #a-문제 · #tx) 주소 끝에 붙이면 그 접기가 펼쳐진 채로 열린다.
_JS = ("(function(){function o(){var e=document.getElementById(location.hash.slice(1));"
       "for(;e;e=e.parentElement){if(e.tagName==='DETAILS')e.open=true}}"
       "addEventListener('hashchange',o);o()})();")

# 색·글자 수치는 앱 화면과 같다(회색 바탕 · 세이지 글자 · 호박색은 「녹음만 근거」 하나 · 연한 파랑은 쪽수·시각).
# 녹음만 근거 문장은 보통 문장과 같은 모양이고 오른쪽 칸에 작은 호박색 글자만 붙는다
# (흰 왼쪽 줄 + 어두운 면 상자는 ★ 강조에만, docs/design.md 5.4). 예상 문제 절은 인쇄하면 통째로 숨긴다.
_CSS = """
:root{--bg:#1F1F1F;--card:#292929;--card2:#333333;--line:#3B3B3B;--line2:#303030;--t:#FFFFFF;--t2:#D6D6D6;--t3:#A3A3A3;--g:#A5BDA0;--sg:#A5BDA0;--am:#D4A85F;--lk:#8FB3D9;
--font:"Segoe UI Variable Text","Segoe UI","Malgun Gothic","맑은 고딕","Apple SD Gothic Neo",sans-serif;--mono:Consolas,"D2Coding",Menlo,monospace;color-scheme:dark}
*{box-sizing:border-box;margin:0}
html{background:var(--bg)}
.nt{background:var(--bg);color:var(--t2);font:17px/1.8 var(--font);padding:0 0 64px;word-break:keep-all}
.nt .wrap{max-width:1000px;margin:0 auto;padding:0 32px}
.nt a{color:inherit;text-decoration:none}
.nt code{font:14px var(--mono);color:var(--t)}
.nt .eb{font:600 12px/16px var(--font);letter-spacing:.08em;color:var(--sg);padding-top:40px}
.nt h1{font-size:34px;line-height:44px;font-weight:700;color:var(--t);margin-top:8px}
.nt .sub{margin-top:8px;font-size:15px;line-height:24px;color:var(--t3)}.nt .sub b{color:var(--t2);font-weight:500}
.nt .stat{display:grid;grid-template-columns:repeat(5,1fr);margin-top:24px;border:1px solid var(--line);border-radius:8px;background:var(--card)}
.nt .stat div{padding:14px 18px;border-left:1px solid var(--line)}.nt .stat div:first-child{border-left:0}
.nt .stat b{display:block;font-size:26px;line-height:34px;color:var(--t);font-weight:600}.nt .stat span{font-size:13px;line-height:18px;color:var(--t3)}
.nt .easy{margin-top:20px;padding:14px 18px;background:var(--card);border-left:3px solid var(--g);border-radius:0 8px 8px 0;font-size:15px;line-height:26px;color:var(--t2)}.nt .easy b{color:var(--t);font-weight:600}
.nt .toc{display:flex;flex-wrap:wrap;gap:8px 28px;margin-top:24px;padding:12px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);font-size:15px;line-height:22px}.nt .toc a{color:var(--t2)}.nt .toc a:hover{color:var(--t)}.nt .toc em{font-style:normal;color:var(--t3);margin-right:6px}
.nt section{margin-top:48px}
.nt h2{font-size:24px;line-height:34px;font-weight:700;color:var(--t);display:flex;align-items:baseline;gap:12px;scroll-margin-top:16px}.nt h2 small{font-size:14px;line-height:20px;font-weight:400;color:var(--t3)}
.nt .lead{font-size:15px;line-height:24px;color:var(--t3);margin:2px 0 16px}
.nt .sum{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 24px;list-style:none;margin-top:14px}
.nt .sum li{padding:12px 0 12px 22px;border-bottom:1px solid var(--line2);position:relative;font-size:18px;line-height:30px;color:var(--t)}.nt .sum li:last-child{border-bottom:0}
.nt .sum li:before{content:"";position:absolute;left:0;top:23px;width:8px;height:8px;background:#8A8A8A}
.nt h3{font-size:20px;line-height:28px;font-weight:700;color:var(--sg);margin:36px 0 2px;display:flex;align-items:baseline;gap:12px;scroll-margin-top:16px}.nt h3 small{margin-left:auto;font-size:13px;line-height:18px;font-weight:400;color:var(--t3);white-space:nowrap}
.nt .sl{list-style:none;padding:0;margin-top:8px;border-top:1px solid var(--line)}
.nt .sl li{display:grid;grid-template-columns:1fr 188px;gap:24px;padding:14px 0;border-bottom:1px solid var(--line2);font-size:17px;line-height:30px;color:var(--t2)}
.nt .sl li b{color:var(--t);font-weight:600}
.nt .tg{font-size:13px;line-height:20px;color:var(--t3);text-align:right;padding-top:5px}.nt .tg i{font-style:normal;font-family:var(--mono);color:var(--lk)}.nt .okc{color:var(--sg)}.nt .tg .ts{display:inline-block;margin-top:2px}
.nt .tg .am{color:var(--am);font-weight:700}.nt .t3{color:var(--t3)}
.nt .ts{font:12px/18px var(--mono);color:var(--lk);border-bottom:1px dotted #5F7C99}.nt .ts:hover{color:var(--t);border-bottom-color:var(--t)}
.nt .sl li.star{background:var(--card2);box-shadow:inset 3px 0 0 #fff;padding-left:16px;margin-left:-16px;color:var(--t)}.nt .sl li.star em{font-style:normal;font-weight:700;margin-right:8px}
.nt .qt{margin:18px 0 0;padding:14px 20px;background:#262626;border-left:3px solid #8A8A8A;border-radius:0 8px 8px 0}.nt .qt p{font-size:17px;line-height:30px;color:var(--t)}.nt .qt cite{display:block;margin-top:4px;font-style:normal;font-size:13px;line-height:20px;color:var(--t3)}.nt .qt .lb{font-size:12px;font-weight:600;color:var(--sg);letter-spacing:.04em;display:block;margin-bottom:2px}
.nt .ex{margin:14px 0 0;padding:14px 20px;border:1px solid var(--line);border-radius:8px;background:var(--card);display:grid;grid-template-columns:1fr 188px;gap:24px}.nt .ex .lb{font-size:12px;font-weight:600;color:var(--sg);display:block}.nt .ex p{font-size:17px;line-height:30px;color:var(--t)}.nt .ex .tg{padding-top:20px}
.nt .tl{margin-top:14px}.nt .tr{display:grid;grid-template-columns:150px 16px 1fr 96px;gap:16px;padding:0 0 26px;position:relative}
.nt .tr:not(:last-child):after{content:"";position:absolute;left:171px;top:24px;bottom:0;width:2px;background:#444}
.nt .tr .tm{font:600 14px/28px var(--mono);color:var(--t3);text-align:right}.nt .tr .mk{width:12px;height:12px;border-radius:50%;background:#6A6A6A;margin-top:8px;position:relative;z-index:1}
.nt .tr b.tt{display:block;font-size:18px;line-height:28px;color:var(--t);font-weight:600}.nt .tr span.d{display:block;font-size:15px;line-height:24px;color:var(--t3)}.nt .tr .pp{font:13px/28px var(--mono);color:var(--lk);text-align:right}
.nt details{margin:10px 0 0}.nt summary{cursor:pointer;display:inline-flex;align-items:center;height:30px;padding:0 12px;border:1px solid var(--line);border-radius:4px;background:var(--card2);color:var(--t);font-size:14px;line-height:20px;list-style:none}.nt summary::-webkit-details-marker{display:none}.nt summary:before{content:"+";font:700 14px var(--mono);color:var(--t2);margin-right:8px}.nt details[open]>summary:before{content:"−"}
.nt .tx{margin-top:10px;border-top:1px solid var(--line2)}.nt .tx div{display:grid;grid-template-columns:78px 1fr auto;gap:16px;padding:9px 0;border-bottom:1px solid var(--line2);font-size:16px;line-height:27px;color:var(--t2)}.nt .tx div:target{background:var(--card);box-shadow:inset 3px 0 0 #fff;padding-left:12px;margin-left:-12px}.nt .tx a.ts,.nt .tx .tm2{padding-top:3px;align-self:start;border-bottom:0;text-decoration:underline dotted #5F7C99;text-underline-offset:3px}.nt .tx .tm2{font:12px/18px var(--mono);color:var(--t3);text-decoration:none}.nt .tx .bk{font-size:12px;color:var(--t3);padding-top:3px;white-space:nowrap}
.nt .q{margin-top:14px;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:18px 24px}
.nt .q .qh{display:flex;gap:14px;align-items:baseline}.nt .q .qn{font:700 14px/26px var(--mono);color:var(--t3)}.nt .q .qtt{font-size:18px;line-height:28px;font-weight:600;color:var(--t)}.nt .q .qs{font-size:13px;line-height:18px;color:var(--t3);margin:4px 0 0 38px}
.nt .q .ch{margin:8px 0 0 38px;padding-left:22px;font-size:16px;line-height:26px;color:var(--t2)}
.nt .q details{margin:12px 0 0 38px}
.nt .ans{margin-top:12px;padding:12px 16px;background:var(--bg);border:1px solid var(--line2);border-radius:4px;font-size:16px;line-height:26px;color:var(--t)}.nt .ans .l{font-size:12px;line-height:16px;color:var(--t3);display:block;margin-bottom:2px}
.nt .rub{list-style:none;padding:0;margin-top:10px}.nt .rub li{padding:6px 0;border-bottom:1px solid var(--line2);font-size:15px;line-height:24px;color:var(--t2)}
.nt .end{margin-top:48px;padding-top:16px;border-top:1px solid var(--line);font-size:13px;line-height:20px;color:var(--t3)}
@media print{html,body{background:#fff!important}.nt{background:#fff!important;color:#222!important}.nt *{background:transparent!important;color:#222!important;box-shadow:none!important;border-color:#bbb!important}.nt h1,.nt h2,.nt h3,.nt .sum li,.nt b{color:#000!important}.nt .toc{display:none}.nt details{display:none!important}.nt .quiz,.nt .txall{display:none!important}}
"""

__all__ = ["render_note_html", "parse_note", "line_kind", "PAGE_REF", "TIME_REF"]
