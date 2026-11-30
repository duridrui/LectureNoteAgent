"""강의 한 편을 처리하는 도구 묶음과 실행 함수.

LLM 에게 보이는 도구(입력에 따라 달라짐)
- list_directory · read_text_file   : 강의 폴더 보기·읽기 (FolderStore — MCP 연결 판으로 바꿀 자리)
- transcribe_audio                  : 녹음이 있을 때만. 받아써서 전사.txt 저장
- transcript_sections               : 이미 있는 전사.txt 를 구간으로 나눔(받아쓰기 생략용)
- read_pdf                          : PDF 가 있고 글자가 있을 때만
- note_section                      : 구간 하나의 노트(같은 LLM 짧은 호출, 맞는 PDF 쪽 3개 붙임)
- merge_notes                       : 구간 노트 합쳐 노트_<모델>.md 저장
- save_questions                    : LLM 이 만든 예상 문제를 문제_<모델>.json 으로 저장
녹음·PDF 경로는 앱이 정하고 LLM 은 인자로 경로를 주지 않는다(다른 파일을 열 길이 없음).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .. import stt
from ..llm.base import LLMClient, LLMError, Message, ToolSpec
from ..pdf import PdfDoc, PdfError, load_pdf, match_pages
from ..settings import Settings
from ..store import FolderStore, StoreError
from ..transcript import TRANSCRIPT_FILE, Section, clock, parse_text, split_sections, to_text
from .loop import AgentResult, Tool, ToolError, run_agent
from .prompts import AGENT_SYSTEM, MERGE_SYSTEM, NOTE_SECTION_SYSTEM

QUESTION_TYPES = ("객관식", "단답형", "서술형")
_READ_CHUNK = 5500  # 루프가 6000자에서 자르므로 그보다 조금 작게 나눠 읽힌다
_PDF_PAGES_PER_CALL = 5

ProgressFn = Callable[[str, float], None]  # (무슨 일, 0.0~1.0)


def file_key(client: LLMClient) -> str:
    """파일 이름에 넣는 모델 이름 — 문서·화면 시안과 같게 소문자(노트_claude.md). 화면에 보일 이름은 client.label."""
    return client.key.lower()


def note_file(client: LLMClient) -> str:
    return f"노트_{file_key(client)}.md"


def questions_file(client: LLMClient) -> str:
    return f"문제_{file_key(client)}.json"


@dataclass
class LectureJob:
    title: str
    store: FolderStore
    client: LLMClient
    settings: Settings
    audio: Path | None = None
    pdf: Path | None = None
    on_progress: ProgressFn = lambda what, frac: None
    cancelled: Callable[[], bool] = lambda: False
    # 실행 중 상태
    sections: list[Section] = field(default_factory=list)
    section_notes: dict[int, str] = field(default_factory=dict)
    _pdf_doc: PdfDoc | None = None
    _pdf_error: str = ""

    # ── 입력 확인 ───────────────────────────────────────────────
    def load_pdf_once(self) -> PdfDoc | None:
        """PDF 는 한 번만 읽는다. 못 읽으면 이유를 남기고 대조 없이 간다."""
        if self.pdf is None or self._pdf_doc is not None or self._pdf_error:
            return self._pdf_doc
        try:
            doc = load_pdf(self.pdf)
        except PdfError as e:
            self._pdf_error = str(e)
            return None
        if not doc.has_text:
            self._pdf_error = "PDF 에 읽을 글자가 없습니다(스캔본). 쪽수 대조를 생략합니다."
            return None
        self._pdf_doc = doc
        return doc

    def pdf_status(self) -> str:
        if self.pdf is None:
            return "PDF 없음 — 쪽수 대조 생략"
        doc = self.load_pdf_once()
        return f"{self.pdf.name} ({doc.count}쪽)" if doc else self._pdf_error

    # ── 도구 구현 ───────────────────────────────────────────────
    def list_directory(self, args: dict[str, Any]) -> str:
        entries = self.store.list_dir(str(args.get("path") or "."))
        if not entries:
            return "(빈 폴더)"
        return "\n".join(f"[폴더] {e.name}" if e.is_dir else f"[파일] {e.name} ({_size(e.size)})" for e in entries)

    def read_text_file(self, args: dict[str, Any]) -> str:
        text = self.store.read_text(str(args["path"]))
        offset = max(0, _int(args.get("offset", 0), "offset"))
        part = text[offset:offset + _READ_CHUNK]
        rest = len(text) - offset - len(part)
        return part + (f"\n…(뒤 {rest}자 남음 — offset={offset + len(part)} 로 이어 읽기)" if rest > 0 else "")

    def transcribe_audio(self, _: dict[str, Any]) -> str:
        if self.audio is None:
            raise ToolError("넣은 녹음 파일이 없습니다.")
        progress = lambda frac: self.on_progress("받아쓰기", frac)  # noqa: E731
        try:
            if self.settings.stt == "groq":
                segs = stt.transcribe_groq(self.audio, self.settings.groq_api_key, self.settings.groq_whisper_model,
                                           progress, self.cancelled)
            else:
                segs = stt.transcribe_local(self.audio, self.settings.whisper_local_model, progress, self.cancelled)
        except stt.SttError as e:
            raise ToolError(str(e)) from e
        if not segs:
            raise ToolError("받아쓴 말이 없습니다(소리가 없거나 너무 작은 녹음).")
        self._write(TRANSCRIPT_FILE, to_text(segs, header=f"{self.title} — {self.audio.name}"))
        return f"받아쓰기 끝, {TRANSCRIPT_FILE} 저장.\n" + self._set_sections(segs)

    def transcript_sections(self, _: dict[str, Any]) -> str:
        if not self.store.exists(TRANSCRIPT_FILE):
            raise ToolError(f"{TRANSCRIPT_FILE} 이 없습니다. transcribe_audio 로 먼저 받아쓰세요.")
        segs = parse_text(self.store.read_text(TRANSCRIPT_FILE))
        if not segs:
            raise ToolError(f"{TRANSCRIPT_FILE} 에서 '[mm:ss] 말' 형식 줄을 찾지 못했습니다.")
        return self._set_sections(segs)

    def read_pdf(self, args: dict[str, Any]) -> str:
        doc = self.load_pdf_once()
        if doc is None:
            raise ToolError(self.pdf_status())
        pages = args.get("pages") or []
        if not pages:
            return f"{doc.count}쪽. 쪽마다 첫 줄:\n{doc.outline()}"
        wanted = [_int(p, "pages") for p in pages][:_PDF_PAGES_PER_CALL]
        bad = [p for p in wanted if not 1 <= p <= doc.count]
        if bad:
            raise ToolError(f"없는 쪽: {bad} (1~{doc.count}쪽)")
        return "\n\n".join(f"[p.{p}]\n{doc.page(p)}" for p in wanted)

    def note_section(self, args: dict[str, Any]) -> str:
        sec = self._section(_int(args["section"], "section"))
        doc = self.load_pdf_once()
        pages = match_pages(doc, sec.text) if doc else []
        user = f"강의: {self.title}\n{sec.label}\n\n[전사문]\n{sec.text}"
        if pages:
            user += "\n\n[맞는 PDF 쪽]\n" + "\n\n".join(f"(p.{p})\n{doc.page(p)}" for p in pages)
        note = self._ask(NOTE_SECTION_SYSTEM, user, 2048)
        self.section_notes[sec.index] = note
        left = [s.index for s in self.sections if s.index not in self.section_notes]
        pdf = ", ".join(f"p.{p}" for p in pages) or "없음"
        return (f"{sec.label} 노트 완료({len(note)}자, 대조 쪽: {pdf}). "
                f"{'남은 구간: ' + str(left) if left else '모든 구간 끝 — merge_notes 를 부르세요.'}\n"
                f"앞부분: {note[:200]}")

    def merge_notes(self, _: dict[str, Any]) -> str:
        if not self.sections:
            raise ToolError("구간이 없습니다. transcribe_audio 또는 transcript_sections 를 먼저 부르세요.")
        left = [s.index for s in self.sections if s.index not in self.section_notes]
        if left:
            raise ToolError(f"노트가 없는 구간이 있습니다: {left}. note_section 을 먼저 부르세요.")
        parts = "\n\n".join(self.section_notes[s.index] for s in self.sections)
        body = self._ask(MERGE_SYSTEM, f"강의 이름: {self.title}\n\n[구간 노트]\n{parts}", 8192)
        meta = (f"> 만든 날 {date.today().isoformat()} · 모델 {self.client.label} · "
                f"구간 {len(self.sections)}개 · PDF {self.pdf_status()}\n\n")
        # 모델이 제목 줄을 썼으면 그 아래에, 안 썼으면 맨 위에 출처 줄을 넣는다.
        if body.startswith("# "):
            head, _, rest = body.partition("\n")
            text = f"{head}\n\n{meta}{rest.lstrip()}"
        else:
            text = f"# {self.title} 강의 노트\n\n{meta}{body}"
        name = note_file(self.client)
        self._write(name, text.rstrip() + "\n")
        return f"{name} 저장({len(text)}자). 이제 read_text_file 로 읽고 예상 문제를 만드세요."

    def save_questions(self, args: dict[str, Any]) -> str:
        raw = args.get("questions")
        if not isinstance(raw, list) or not raw:
            raise ToolError("questions 는 문제 객체의 목록이어야 합니다.")
        doc = self.load_pdf_once()
        clean, problems = [], []
        for i, q in enumerate(raw, start=1):
            if not isinstance(q, dict):
                problems.append(f"{i}번: 객체가 아님")
                continue
            item = {k: str(q.get(k) or "").strip() for k in ("type", "question", "answer", "rubric")}
            missing = [k for k, v in item.items() if not v]
            if missing:
                problems.append(f"{i}번: {', '.join(missing)} 비어 있음")
                continue
            if item["type"] not in QUESTION_TYPES:
                problems.append(f"{i}번: type 은 {'/'.join(QUESTION_TYPES)} 중 하나")
                continue
            choices = [str(c).strip() for c in q.get("choices") or [] if str(c).strip()]
            if item["type"] == "객관식" and len(choices) < 2:
                problems.append(f"{i}번: 객관식은 choices 가 2개 이상")
                continue
            if choices:
                item["choices"] = choices
            pages = [p for p in (_safe_int(x) for x in q.get("pages") or []) if p and (not doc or p <= doc.count)]
            if pages:
                item["pages"] = sorted(set(pages))
            clean.append(item)
        if problems:
            raise ToolError("고칠 문제가 있어 저장하지 않았습니다: " + "; ".join(problems))
        name = questions_file(self.client)
        data = {"lecture": self.title, "model": self.client.label, "made": date.today().isoformat(),
                "questions": clean}
        self._write(name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return f"{name} 저장(문제 {len(clean)}개)."

    # ── 도우미 ──────────────────────────────────────────────────
    def _set_sections(self, segs: list[stt.Segment]) -> str:
        self.sections = split_sections(segs)
        self.section_notes.clear()
        rows = "\n".join(f"- {s.label}" for s in self.sections)
        return f"강의 길이 {clock(segs[-1].end)}, 구간 {len(self.sections)}개:\n{rows}"

    def _section(self, n: int) -> Section:
        if not self.sections:
            raise ToolError("구간이 없습니다. transcribe_audio 또는 transcript_sections 를 먼저 부르세요.")
        if not 1 <= n <= len(self.sections):
            raise ToolError(f"구간 번호는 1~{len(self.sections)} 입니다.")
        return self.sections[n - 1]

    def _ask(self, system: str, user: str, max_tokens: int) -> str:
        if self.cancelled():
            raise stt.Cancelled()
        reply = self.client.chat(system, [Message(role="user", text=user)], None, max_tokens=max_tokens)
        if not reply.text.strip():
            raise ToolError("모델이 빈 노트를 돌려주었습니다. 다시 시도하세요.")
        return reply.text.strip()

    def _write(self, name: str, text: str) -> None:
        try:
            written = self.store.write_text(name, text)
        except StoreError as e:
            raise ToolError(str(e)) from e
        if not written:
            raise ToolError(f"사용자가 {name} 덮어쓰기를 거절했습니다. 이 파일은 저장하지 않았습니다.")

    # ── 도구 목록 ───────────────────────────────────────────────
    def tools(self) -> list[Tool]:
        obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
        out = [
            Tool(ToolSpec("list_directory", "강의 폴더(또는 그 안 폴더)의 파일 목록을 본다.",
                          obj({"path": {"type": "string", "description": "강의 폴더 안 상대 경로, 기본 '.'"}})),
                 self.list_directory),
            Tool(ToolSpec("read_text_file", f"강의 폴더 안 글 파일을 읽는다. 길면 {_READ_CHUNK}자씩, offset 으로 이어 읽는다.",
                          obj({"path": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}}, ["path"])),
                 self.read_text_file),
            Tool(ToolSpec("transcript_sections", f"이미 있는 {TRANSCRIPT_FILE} 을 10분 안팎 구간으로 나눠 구간 목록을 돌려준다.",
                          obj({})), self.transcript_sections),
        ]
        if self.audio is not None:
            out.append(Tool(ToolSpec("transcribe_audio",
                                     f"넣은 강의 녹음을 받아써 {TRANSCRIPT_FILE} 로 저장하고 구간 목록을 돌려준다. 오래 걸린다.",
                                     obj({})), self.transcribe_audio))
        if self.pdf is not None and self.load_pdf_once() is not None:
            out.append(Tool(ToolSpec("read_pdf",
                                     f"강의 PDF 를 읽는다. pages 를 비우면 쪽마다 첫 줄 목록, 주면 그 쪽 글(한 번에 {_PDF_PAGES_PER_CALL}쪽까지).",
                                     obj({"pages": {"type": "array", "items": {"type": "integer"}}})), self.read_pdf))
        out += [
            Tool(ToolSpec("note_section", "구간 하나의 노트를 만든다(맞는 PDF 쪽과 대조). 모든 구간에 한 번씩.",
                          obj({"section": {"type": "integer", "minimum": 1}}, ["section"])), self.note_section),
            Tool(ToolSpec("merge_notes", "구간 노트를 모두 합쳐 노트 파일로 저장한다. 모든 구간 노트가 끝난 뒤에.",
                          obj({})), self.merge_notes),
            Tool(ToolSpec("save_questions", "예상 문제를 파일로 저장한다.", obj({"questions": {
                "type": "array", "minItems": 1,
                "items": obj({
                    "type": {"type": "string", "enum": list(QUESTION_TYPES)},
                    "question": {"type": "string"},
                    "choices": {"type": "array", "items": {"type": "string"}, "description": "객관식 보기"},
                    "answer": {"type": "string"},
                    "rubric": {"type": "string", "description": "채점 기준"},
                    "pages": {"type": "array", "items": {"type": "integer"}, "description": "근거 PDF 쪽"},
                }, ["type", "question", "answer", "rubric"]),
            }}, ["questions"])), self.save_questions),
        ]
        return out

    def missing_outputs(self) -> str | None:
        need = [n for n in (note_file(self.client), questions_file(self.client)) if not self.store.exists(n)]
        if not need:
            return None
        return f"아직 {', '.join(need)} 이(가) 없습니다. 일하는 순서대로 이어서 만들어 저장하세요."

    def goal(self) -> str:
        audio = self.audio.name if self.audio else "없음(폴더의 전사.txt 사용)"
        return (f"강의 이름: {self.title}\n녹음: {audio}\nPDF: {self.pdf_status()}\n"
                f"만들 파일: {note_file(self.client)}, {questions_file(self.client)}\n"
                "이 강의의 노트와 예상 문제를 만들어 강의 폴더에 저장하세요.")


def run_lecture(job: LectureJob, **loop_kwargs: Any) -> AgentResult:
    """강의 한 편을 에이전트로 처리한다. loop_kwargs 는 run_agent 로(on_event, max_tool_calls 등)."""
    if job.audio is None and not job.store.exists(TRANSCRIPT_FILE):
        raise ValueError("녹음 파일을 넣거나, 강의 폴더에 전사.txt 가 있어야 합니다.")
    if job.audio is not None and not job.audio.is_file():
        raise ValueError(f"녹음 파일을 찾을 수 없습니다: {job.audio}")
    if job.pdf is not None and not job.pdf.is_file():
        raise ValueError(f"PDF 파일을 찾을 수 없습니다: {job.pdf}")
    return run_agent(job.client, AGENT_SYSTEM, job.goal(), job.tools(), check_done=job.missing_outputs,
                     cancelled=job.cancelled, **loop_kwargs)


def _int(v: Any, name: str) -> int:
    n = _safe_int(v)
    if n is None:
        raise ToolError(f"{name} 는 정수여야 합니다: {v!r}")
    return n


def _safe_int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _size(n: int) -> str:
    return f"{n}B" if n < 1024 else f"{n // 1024}KB"


__all__ = ["LectureJob", "run_lecture", "note_file", "questions_file", "LLMError"]
