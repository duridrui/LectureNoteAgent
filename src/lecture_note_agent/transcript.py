"""전사문 자료형과 구간 나누기.

긴 강의(75~100분)는 한 번에 LLM 문맥에 넣기 어렵고, Groq 무료 한도(분당 토큰)에도 걸린다.
그래서 시간 구간(기본 10분)으로 나눠 구간별 노트를 만든 뒤 합친다(map-reduce).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TRANSCRIPT_FILE = "전사.txt"
_LINE = re.compile(r"^\[(\d+):(\d{2})(?::(\d{2}))?\]\s?(.*)$")


@dataclass(frozen=True)
class Segment:
    start: float  # 초
    end: float
    text: str


@dataclass(frozen=True)
class Section:
    index: int  # 1부터
    start: float
    end: float
    text: str   # "[mm:ss] 말" 줄들

    @property
    def label(self) -> str:
        return f"구간 {self.index} ({clock(self.start)}~{clock(self.end)})"


def clock(seconds: float) -> str:
    """초 → mm:ss (한 시간이 넘으면 h:mm:ss)."""
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def to_text(segments: list[Segment], header: str = "") -> str:
    lines = [f"# {header}"] if header else []
    lines += [f"[{clock(s.start)}] {s.text.strip()}" for s in segments if s.text.strip()]
    return "\n".join(lines) + "\n"


def parse_text(text: str) -> list[Segment]:
    """to_text 로 저장한 전사.txt 를 다시 읽는다(같은 강의를 다시 돌릴 때 받아쓰기 생략용).
    끝 시각은 저장하지 않으므로 다음 줄 시작으로 채운다."""
    starts: list[tuple[float, str]] = []
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        a, b, c, said = m.groups()
        secs = int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)
        starts.append((float(secs), said))
    segs = []
    for i, (st, said) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else st + 5
        segs.append(Segment(st, end, said))
    return segs


def split_sections(segments: list[Segment], target_sec: float = 600, min_last_sec: float = 180) -> list[Section]:
    """말 단위(segment)를 끊지 않고 target_sec 정도씩 묶는다.
    마지막 구간이 min_last_sec 보다 짧으면 앞 구간에 붙인다(3분짜리 노트는 쓸모가 적다)."""
    segs = [s for s in segments if s.text.strip()]
    if not segs:
        return []
    groups: list[list[Segment]] = [[]]
    for s in segs:
        if groups[-1] and s.start - groups[-1][0].start >= target_sec:
            groups.append([])
        groups[-1].append(s)
    if len(groups) > 1 and groups[-1][-1].end - groups[-1][0].start < min_last_sec:
        groups[-2].extend(groups.pop())
    return [
        Section(i, g[0].start, g[-1].end, to_text(g).rstrip("\n"))
        for i, g in enumerate(groups, start=1)
    ]
