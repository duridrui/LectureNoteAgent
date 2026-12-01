"""강의 한 편을 처리하는 도구 묶음과 실행 함수.

LLM 에게 보이는 도구(입력에 따라 달라짐)
- list_directory · read_text_file   : 강의 폴더 보기·읽기 (FolderStore — MCP 연결 판으로 바꿀 자리)
- transcribe_audio                  : 녹음이 있을 때만. 받아써서 전사.txt 저장
- transcript_sections               : 이미 있는 전사.txt 를 구간으로 나눔(받아쓰기 생략용)
- read_pdf                          : PDF 가 있고 글자가 있을 때만
- note_section                      : 구간 하나의 노트(같은 LLM 짧은 호출, 맞는 PDF 쪽 3개 붙임)
- merge_notes                       : 구간 노트 합쳐 노트_<모델>.md 와 같은 노트의 html(노트_<모델>.html) 저장
- save_questions                    : LLM 이 만든 예상 문제를 문제_<모델>.json 으로 저장(html 노트에도 넣음)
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
from ..note_html import NO_PAGE, render_note_html
from ..pdf import PdfDoc, PdfError, load_pdf, match_pages
from ..settings import Settings
from ..store import FolderStore, StoreError
from ..transcript import TRANSCRIPT_FILE, Section, Segment, clock, parse_text, split_sections, to_text
from .loop import AgentResult, Tool, ToolError, run_agent
from .prompts import AGENT_SYSTEM, MERGE_SHORTER, MERGE_SYSTEM, NOTE_SECTION_SYSTEM

QUESTION_TYPES = ("객관식", "단답형", "서술형")
MAX_QUESTIONS = 10  # 지시문은 10문제 이하(보통 객관식 4·단답형 2·서술형 4) — 더 많으면 저장하지 않고 골라 달라고 돌려준다
_READ_CHUNK = 5500  # 루프가 6000자에서 자르므로 그보다 조금 작게 나눠 읽힌다
_PDF_PAGES_PER_CALL = 5
_MATCH_PAGES = 4  # 구간 노트에 붙여 주는 PDF 쪽 수 — 쪽수 표기 (p.N) 를 붙일 후보
# 출력 한도(토큰). 생각(thinking)을 하는 모델은 생각도 이 한도를 쓰므로 노트 길이보다 넉넉히 준다.
NOTE_TOKENS = 12000     # 구간 노트 하나(개념마다 설명·강의에서 한 말·예시를 쓰는 두꺼운 양식)
MERGE_TOKENS = 32000    # 합친 노트 한 편(긴 강의는 구간 노트만 2만 자가 넘는다)
AGENT_TOKENS = 16000    # 에이전트 한 턴(예상 문제 10개를 한 번에 저장하는 도구 호출 포함)

ProgressFn = Callable[[str, float], None]  # (무슨 일, 0.0~1.0)


def file_key(client: LLMClient) -> str:
    """파일 이름에 넣는 모델 이름 — 문서·화면 시안과 같게 소문자(노트_claude.md). 화면에 보일 이름은 client.label."""
    return client.key.lower()


def note_file(client: LLMClient) -> str:
    return f"노트_{file_key(client)}.md"


def note_html_file(client: LLMClient) -> str:
    return f"노트_{file_key(client)}.html"


def questions_file(client: LLMClient) -> str:
    return f"문제_{file_key(client)}.json"


def count_types(questions: list[dict[str, Any]]) -> dict[str, int]:
    """저장한 문제의 종류별 개수 — 모델이 세지 않고 앱이 센다."""
    return {t: sum(1 for q in questions if q.get("type") == t) for t in QUESTION_TYPES}


def counts_text(questions: list[dict[str, Any]]) -> str:
    return f"문제 {len(questions)}개: " + " · ".join(f"{t} {n}" for t, n in count_types(questions).items())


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
    on_device: stt.DeviceFn = lambda dev: None  # 로컬 받아쓰기 장치와 준비 상황
    # 실행 중 상태
    sections: list[Section] = field(default_factory=list)
    section_notes: dict[int, str] = field(default_factory=dict)
    # html 노트에 쓰는 것: 받아쓰기 줄(시각) · 구간마다 대조한 PDF 쪽 · 이번에 저장한 노트 md · 저장한 예상 문제
    segments: list[Segment] = field(default_factory=list)
    section_pages: dict[int, list[int]] = field(default_factory=dict)
    note_md: str = ""
    questions: list[dict[str, Any]] = field(default_factory=list)
    # 이번 실행에서 실제로 쓴 파일 · 사용자가 덮어쓰지 않기로 한 파일 · 저장 도구가 실패한 이유(파일 이름 → 이유)
    # 폴더에 예전 파일이 있어도 이번에 쓰지 않았으면 '다 함'이 아니다.
    written: set[str] = field(default_factory=set)
    declined: set[str] = field(default_factory=set)
    failures: dict[str, str] = field(default_factory=dict)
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
        if not doc:
            return self._pdf_error
        # 그림으로만 된 쪽이 많으면 쪽수를 붙일 수 있는 쪽이 적다 — 녹음만 근거가 많은 까닭을 보이게
        text = _text_pages(doc)
        return f"{self.pdf.name} ({doc.count}쪽)" + (f" · 글자 있는 쪽 {text}쪽" if text < doc.count else "")

    # ── 도구 구현 ───────────────────────────────────────────────
    def list_directory(self, args: dict[str, Any]) -> str:
        entries = self.store.list_dir(str(args.get("path") or "."))
        if not entries:
            return "(빈 폴더)"
        # 크기를 모르면(MCP 서버 목록) 적지 않는다 — 0B 로 적으면 모델이 빈 파일로 읽는다
        return "\n".join(f"[폴더] {e.name}" if e.is_dir else f"[파일] {e.name}" + (f" ({_size(e.size)})" if e.size is not None else "")
                         for e in entries)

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
                # local·gpu: GPU 가 되면 GPU(라이브러리가 없으면 받음), 아니면 CPU / cpu: 사용자가 CPU 를 고름
                segs = stt.transcribe_local(self.audio, self.settings.whisper_local_model, progress, self.cancelled,
                                            self.on_device, cpu_only=self.settings.stt == "cpu")
        except stt.SttError as e:
            raise ToolError(str(e)) from e
        if not segs:
            raise ToolError("받아쓴 말이 없습니다(소리가 없거나 너무 작은 녹음).")
        self._write({TRANSCRIPT_FILE: to_text(segs, header=f"{self.title} — {self.audio.name}")})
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
        pages = match_pages(doc, sec.text, k=_MATCH_PAGES) if doc else []
        user = f"강의: {self.title}\n{sec.label}\n\n[전사문]\n{sec.text}"
        if pages:
            user += "\n\n[맞는 PDF 쪽]\n" + "\n\n".join(f"(p.{p})\n{doc.page(p)}" for p in pages)
        note = self._ask(NOTE_SECTION_SYSTEM, user, NOTE_TOKENS)
        self.section_notes[sec.index] = note
        self.section_pages[sec.index] = pages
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
        body, how = self._merge(f"강의 이름: {self.title}\n\n[구간 노트]\n{parts}")
        meta = (f"> 만든 날 {date.today().isoformat()} · 모델 {self.client.label} · "
                f"구간 {len(self.sections)}개 · PDF {self.pdf_status()}{' · ' + how if how else ''}\n\n")
        # 모델이 제목 줄을 썼으면 그 아래에, 안 썼으면 맨 위에 출처 줄을 넣는다.
        if body.startswith("# "):
            head, _, rest = body.partition("\n")
            text = f"{head}\n\n{meta}{rest.lstrip()}"
        else:
            text = f"# {self.title} 강의 노트\n\n{meta}{body}"
        name, page = note_file(self.client), note_html_file(self.client)
        text = text.rstrip() + "\n"
        # md 와 html 은 한 묶음 — 덮어쓰기는 한 번만 묻고, 거절하면 둘 다 쓰지 않는다
        self._write({name: text, page: self._note_html(text, [])})
        self.note_md = text
        return (f"{name} 저장({len(text)}자{', ' + how if how else ''}), 같은 노트를 {page} 로도 저장. "
                "이제 read_text_file 로 노트를 읽고 예상 문제를 만드세요.")

    def _note_html(self, note_md: str, questions: list[dict[str, Any]]) -> str:
        doc = self.load_pdf_once()
        return render_note_html(
            title=self.title, model_label=self.client.label, file_name=note_html_file(self.client), note_md=note_md,
            sections=self.sections, section_notes=self.section_notes, section_pages=self.section_pages,
            segments=self.segments, questions=questions, pdf_name=self.pdf.name if doc and self.pdf else "",
            pdf_pages=doc.count if doc else 0, pdf_text_pages=_text_pages(doc) if doc else 0,
            audio_name=self.audio.name if self.audio else "")

    def _merge(self, user: str) -> tuple[str, str]:
        """구간 노트를 합친 본문과, 보통과 다르게 합쳤으면 그 사정.
        출력 한도에서 끊기면 더 짧게 한 번 더 부탁하고, 그래도 끊기면 앱이 구간 노트를 양식대로 이어 붙인다 —
        긴 강의라서 합치기가 끊겨 노트가 하나도 남지 않는 일이 없게."""
        try:
            return self._ask(MERGE_SYSTEM, user, MERGE_TOKENS), ""
        except ToolError:
            pass
        try:
            return self._ask(MERGE_SYSTEM, user + MERGE_SHORTER, MERGE_TOKENS), "한 번 끊겨 더 짧게 다시 합침"
        except ToolError:
            return self._joined_sections(), "모델의 합치기가 두 번 끊겨 구간 노트를 이어 붙임"

    def _joined_sections(self) -> str:
        """모델 없이 구간 노트를 노트 양식(한눈에 요약·개념 정리·교수님 강조·시간순 흐름)대로 이어 붙인다."""
        notes = [self.section_notes[s.index] for s in self.sections]
        emph = [ln.strip() for n in notes for ln in n.splitlines() if ln.strip().startswith(("- **강조**", "* **강조**"))]
        flow = []
        for s, n in zip(self.sections, notes):
            head = next((ln[4:].strip() for ln in n.splitlines() if ln.startswith("### ")), s.label)
            flow.append(f"- {clock(s.start)}~{clock(s.end)} {head}")
        return "\n\n".join([
            f"# {self.title} 강의 노트",
            "## 한눈에 요약\n- 노트가 길어 모델이 한 편으로 줄이지 못했습니다. 아래는 구간 노트를 차례로 이어 붙인 것입니다.",
            "## 개념 정리\n" + "\n\n".join(notes),
            "## 교수님 강조\n" + ("\n".join(emph) if emph else "- 따로 강조한 부분 없음"),
            "## 시간순 흐름\n" + "\n".join(flow),
        ])

    def save_questions(self, args: dict[str, Any]) -> str:
        raw = args.get("questions")
        if not isinstance(raw, list) or not raw:
            raise ToolError("questions 는 문제 객체의 목록이어야 합니다.")
        if len(raw) > MAX_QUESTIONS:
            raise ToolError(f"문제는 {MAX_QUESTIONS}개까지입니다({len(raw)}개 옴). "
                            f"가장 중요한 {MAX_QUESTIONS}개만 골라 다시 저장하세요.")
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
        self._write({name: json.dumps(data, ensure_ascii=False, indent=2) + "\n"})
        self.questions = clean
        out = f"{name} 저장({counts_text(clean)})."
        # 이번 실행에서 쓴 html 노트에 예상 문제를 넣는다(방금 이 실행이 쓴 파일이라 다시 묻지 않는다)
        page = note_html_file(self.client)
        if page in self.written and self.note_md:
            try:
                self._write({page: self._note_html(self.note_md, clean)})
                out += f" {page} 에도 예상 문제를 넣음."
            except ToolError as e:
                out += f" ({page} 에 예상 문제를 넣지 못함: {e})"
        return out + " 끝맺는 말에는 이 문장의 문제 수를 그대로 쓰세요."

    # ── 도우미 ──────────────────────────────────────────────────
    def _set_sections(self, segs: list[stt.Segment]) -> str:
        self.segments = [s for s in segs if s.text.strip()]
        self.sections = split_sections(segs)
        self.section_notes.clear()
        self.section_pages.clear()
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
        # 생각(thinking)에 출력 한도를 다 쓰면 글이 비거나 중간에 끊긴다 — 짧은 노트를 저장하지 않고 다시 하게 한다.
        if reply.stop == "length":
            raise ToolError(f"모델 답이 출력 한도({max_tokens}토큰)에서 끊겼습니다"
                            f"({len(reply.text.strip())}자만 옴). 같은 도구를 다시 부르세요.")
        if not reply.text.strip():
            raise ToolError("모델이 빈 노트를 돌려주었습니다. 같은 도구를 다시 부르세요.")
        # 지시해도 모델이 쪽수 자리에 '(p.-)' 같은 빈 표시를 남기곤 한다 — 저장하는 노트(md)에도 남지 않게 지운다.
        return NO_PAGE.sub("", reply.text.strip())

    def _write(self, files: dict[str, str]) -> None:
        """한 묶음(노트 md·html 또는 문제 json)을 쓴다. 덮어쓰기 질문은 묶음마다 한 번."""
        try:
            written = self.store.write_texts(files)
        except StoreError as e:
            raise ToolError(str(e)) from e
        names = ", ".join(files)
        if not written:
            self.declined.update(files)
            raise ToolError(f"사용자가 {names} 덮어쓰기를 거절했습니다. 이 파일은 저장하지 않았습니다. "
                            "같은 파일을 다시 저장하려 하지 마세요.")
        self.written.update(files)
        self.declined.difference_update(files)

    def _remembering(self, run: Callable[[dict[str, Any]], str], output: Callable[[], str]) -> Callable:
        """저장 도구가 실패하면 그 이유를 남긴다 — 끝내 저장하지 못했을 때 화면에 진짜 이유를 보이려고."""
        def wrapped(args: dict[str, Any]) -> str:
            try:
                return run(args)
            except ToolError as e:
                self.failures[output()] = str(e)
                raise
        return wrapped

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
            Tool(ToolSpec("merge_notes", "구간 노트를 모두 합쳐 노트 파일(md, 같은 노트의 html)로 저장한다. "
                          "모든 구간 노트가 끝난 뒤에.",
                          obj({})), self._remembering(self.merge_notes, lambda: note_file(self.client))),
            Tool(ToolSpec("save_questions", f"예상 문제를 파일로 저장한다. {MAX_QUESTIONS}개 이하를 한 번에 "
                          "(보통 객관식 4 · 단답형 2 · 서술형 4 = 10개).", obj({"questions": {
                "type": "array", "minItems": 1, "maxItems": MAX_QUESTIONS,
                "items": obj({
                    "type": {"type": "string", "enum": list(QUESTION_TYPES)},
                    "question": {"type": "string"},
                    "choices": {"type": "array", "items": {"type": "string"}, "description": "객관식 보기"},
                    "answer": {"type": "string"},
                    "rubric": {"type": "string", "description": "채점 기준"},
                    "pages": {"type": "array", "items": {"type": "integer"}, "description": "근거 PDF 쪽"},
                }, ["type", "question", "answer", "rubric"]),
            }}, ["questions"])), self._remembering(self.save_questions, lambda: questions_file(self.client))),
        ]
        return out

    def outputs(self) -> tuple[str, str]:
        """다 만들었는지 따지는 결과 파일(html 노트는 노트 md 와 한 묶음이라 따로 세지 않는다)."""
        return note_file(self.client), questions_file(self.client)

    def files(self) -> tuple[str, str, str]:
        """이번 실행에서 쓸 수 있는 파일 모두 — 화면에 '이번에 저장한 파일'로 보일 순서."""
        return note_file(self.client), note_html_file(self.client), questions_file(self.client)

    def note_declined(self) -> bool:
        """사용자가 노트 덮어쓰기를 거절했는가. 그러면 문제 파일을 또 묻지 않고 그 실행을 멈춘다
        (예전 노트를 두기로 한 사람에게 문제 파일 덮어쓰기를 다시 묻지 않으려고)."""
        return note_file(self.client) in self.declined

    def missing_outputs(self) -> str | None:
        """에이전트가 끝내려 할 때 재촉할 말. 폴더에 예전 파일이 있어도 이번에 쓰지 않았으면 빠진 것으로 본다.
        사용자가 덮어쓰지 않기로 한 파일은 다시 재촉하지 않는다(또 물어보게 되므로)."""
        need = [n for n in self.outputs() if n not in self.written and n not in self.declined]
        if not need:
            return None
        return f"이번 실행에서 아직 {', '.join(need)} 을(를) 저장하지 않았습니다. 일하는 순서대로 이어서 만들어 저장하세요."

    def unwritten_reason(self) -> str:
        """이번 실행에서 쓰지 못한 결과 파일과 그 이유. 다 썼으면 빈 글."""
        reasons = []
        for name in self.outputs():
            if name in self.written:
                continue
            if name in self.declined:
                reasons.append(f"{name}: 덮어쓰지 않기로 해 저장하지 않음")
            elif self.note_declined() and name not in self.failures:
                reasons.append(f"{name}: 노트를 덮어쓰지 않기로 해 여기서 멈춤")
            else:
                reasons.append(f"{name}: {self.failures.get(name, '에이전트가 저장하지 않고 끝냄')}")
        return " · ".join(reasons)

    def goal(self) -> str:
        audio = self.audio.name if self.audio else "없음(폴더의 전사.txt 사용)"
        return (f"강의 이름: {self.title}\n녹음: {audio}\nPDF: {self.pdf_status()}\n"
                f"만들 파일: {note_file(self.client)}, {questions_file(self.client)}\n"
                "이 강의의 노트와 예상 문제를 만들어 강의 폴더에 저장하세요.")


# 강의 한 편의 도구 호출 한도(화면·명령줄 공통). 실제 강의 한 편에 23번쯤 쓰므로, 구간 하나를 다시 만들거나
# 파일을 한 번 더 읽어도 문제 저장 전에 한도에 닿지 않게 여유를 둔다.
MAX_TOOL_CALLS = 32


def run_lecture(job: LectureJob, **loop_kwargs: Any) -> AgentResult:
    """강의 한 편을 에이전트로 처리한다. loop_kwargs 는 run_agent 로(on_event, max_tool_calls 등)."""
    loop_kwargs.setdefault("max_tool_calls", MAX_TOOL_CALLS)
    if job.audio is None and not job.store.exists(TRANSCRIPT_FILE):
        raise ValueError("녹음 파일을 넣거나, 강의 폴더에 전사.txt 가 있어야 합니다.")
    if job.audio is not None and not job.audio.is_file():
        raise ValueError(f"녹음 파일을 찾을 수 없습니다: {job.audio}")
    if job.pdf is not None and not job.pdf.is_file():
        raise ValueError(f"PDF 파일을 찾을 수 없습니다: {job.pdf}")
    loop_kwargs.setdefault("max_tokens", AGENT_TOKENS)
    # 노트 덮어쓰기를 거절하면 다음 도구를 부르기 전에 멈춘다(사용자 중지와 같은 길).
    res = run_agent(job.client, AGENT_SYSTEM, job.goal(), job.tools(), check_done=job.missing_outputs,
                    cancelled=lambda: job.cancelled() or job.note_declined(), **loop_kwargs)
    if res.status == "cancelled" and not job.cancelled():  # 사용자 중지가 아니라 노트 거절로 멈춤
        res.status = "incomplete"
    # 노트·문제를 이번에 다 쓰지 못했으면 '다 함'이 아니다(덮어쓰기 거절·저장 실패 — 예전 파일이 남아 있어도).
    reason = job.unwritten_reason()
    if reason and res.status in ("done", "incomplete"):
        res.status, res.error = "incomplete", reason
    elif reason and res.status == "limit":
        res.error = f"{res.error} · {reason}"
    return res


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


def _text_pages(doc: PdfDoc) -> int:
    return sum(1 for p in doc.pages if p.strip())


__all__ = ["LectureJob", "run_lecture", "note_file", "note_html_file", "questions_file", "count_types", "LLMError"]
