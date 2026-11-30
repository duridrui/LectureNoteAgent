"""화면(pywebview)과 앱 기능을 잇는 다리.

pywebview 가 이 클래스의 공개 메서드를 JS 에 window.pywebview.api.<이름> 으로 내놓는다.
화면 없이도 시험할 수 있게 판단·검사는 모두 여기에 두고, JS 는 보여 주기만 한다.
밑줄로 시작하는 속성·메서드는 JS 에 보이지 않는다(pywebview 규칙) → 설정·창·작업 상태는 모두 밑줄로 둔다.

권한 최소화(docs/design.md 6절)
- 저장된 API 키는 JS 로 돌려보내지 않는다. '설정됨' 여부와 가린 값(mask_secret)만 보낸다.
- 키 저장은 명령줄 set-key 와 같은 설정 파일·같은 칸에 save_settings 로 한다.
- 녹음·PDF 는 사용자가 고른 파일을 읽기만 한다.
"""

from __future__ import annotations

import importlib.util
import os
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import stt
from .pdf import PdfError, load_pdf
from .paths import data_root, safe_folder_name
from .settings import MODEL_LABELS, Settings, load_settings, mask_secret, save_settings, settings_path, with_env_keys
from .stt import AUDIO_EXTS
from .transcript import TRANSCRIPT_FILE

# 화면에 보일 모델 순서와 칩 색(유료·무료·로컬). 키가 필요한 모델은 key 에 설정 칸 이름.
MODELS: dict[str, dict[str, str]] = {
    "claude": {"tier": "paid", "key": "claude_api_key"},
    "groq": {"tier": "free", "key": "groq_api_key"},
    "ollama": {"tier": "loc", "key": ""},
}
# 노트·문제 파일 이름의 모델 이름은 설정의 모델 이름과 같은 소문자다(노트_claude.md · 문제_groq.json).
KEY_FIELDS = {"claude": "claude_api_key", "groq": "groq_api_key"}

PickFn = Callable[[str], "str | None"]  # "audio" | "pdf" → 고른 경로(취소하면 None)


def _probe_ollama(url: str) -> bool:
    """Ollama 가 켜져 있는지(design.md 8절 '시작 전에 연결을 확인')."""
    try:
        urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=1.5).close()
        return True
    except (OSError, ValueError):
        return False


def _has_local_whisper() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


class Api:
    def __init__(self, *, settings_file: Path | None = None, root: Path | None = None,
                 pick: PickFn | None = None, environ: dict[str, str] | None = None,
                 probe_ollama: Callable[[str], bool] = _probe_ollama,
                 has_local_whisper: Callable[[], bool] = _has_local_whisper,
                 audio_duration: Callable[[Path], float] = stt.audio_duration):
        self._settings_file = settings_file or settings_path()
        self._root = root or data_root()
        self._pick = pick
        self._environ = os.environ if environ is None else environ
        self._probe = probe_ollama
        self._has_local_whisper = has_local_whisper
        self._audio_duration = audio_duration
        self._pdf: Path | None = None  # 마지막으로 고른 강의 PDF(노트 화면의 쪽 그림용)

    # ── 상태 ────────────────────────────────────────────────────
    def state(self) -> dict[str, Any]:
        """화면을 처음 그릴 때 필요한 것. 키는 '설정됨' 여부와 가린 값만."""
        s = self._settings()
        return {
            "keys": self._key_state(),
            "stt": s.stt,
            "models": [{"id": m, "label": MODEL_LABELS[m], "tier": MODELS[m]["tier"]} for m in MODELS],
            "default_model": s.model,
            "root": str(self._root),
            "ollama_url": s.ollama_url,
            "settings_file": str(self._settings_file),
        }

    def ollama_status(self) -> dict[str, Any]:
        url = self._settings().ollama_url
        return {"url": url, "ok": bool(self._probe(url))}

    # ── 넣기: 파일 고르기와 입력 검사 ───────────────────────────
    def pick_file(self, kind: str) -> dict[str, Any]:
        if kind not in ("audio", "pdf"):
            return {"ok": False, "error": "고를 수 없는 파일 종류예요."}
        if self._pick is None:
            return {"ok": False, "error": "파일 고르기 창을 열 수 없어요."}
        path = self._pick(kind)
        if not path:
            return {"ok": False, "cancelled": True}
        return self._file_info(kind, Path(path))

    def check(self, params: dict[str, Any]) -> dict[str, Any]:
        """[노트 만들기]를 눌러도 되는지. 안 되면 사용자가 고칠 수 있는 말로 이유를 돌려준다."""
        req = _request(params)
        s = self._settings()
        problems: list[str] = []
        folder = self._folder(req["title"]) if req["title"] else None
        has_transcript = bool(folder and (folder / TRANSCRIPT_FILE).is_file())
        if not req["title"]:
            problems.append("강의 이름을 적어 주세요.")
        audio, pdf = req["audio"], req["pdf"]
        if audio is not None and (not audio.is_file() or audio.suffix.lower() not in AUDIO_EXTS):
            problems.append("녹음 파일을 다시 골라 주세요(찾을 수 없거나 녹음 형식이 아니에요).")
        elif audio is None and req["title"] and not has_transcript:
            problems.append(f"녹음 파일을 고르세요(강의 폴더에 {TRANSCRIPT_FILE}이 없어요).")
        if pdf is not None and (not pdf.is_file() or pdf.suffix.lower() != ".pdf"):
            problems.append("강의 PDF를 다시 골라 주세요.")
        model = req["model"]
        if not model:
            problems.append("노트 만들 모델을 고르세요.")
        elif MODELS[model]["key"] and not getattr(s, MODELS[model]["key"]):
            problems.append(f"{MODEL_LABELS[model]} API 키가 없어요. 설정에서 넣어 주세요.")
        if audio is not None and not has_transcript:  # 받아쓰기를 실제로 할 때만 본다
            if req["stt"] == "groq" and not s.groq_api_key and model != "groq":
                problems.append("인터넷 받아쓰기(Groq)에는 Groq API 키가 필요해요.")
            if req["stt"] == "local" and not self._has_local_whisper():
                problems.append("이 PC에는 받아쓰기 프로그램(faster-whisper)이 없어요. '인터넷으로 (Groq)'를 고르세요.")
        existing = []  # 이 강의 폴더에 이미 노트가 있는 모델
        if folder and folder.is_dir():
            existing = [m for m in MODELS if (folder / f"노트_{m}.md").is_file()]
        return {"ok": not problems, "problems": problems, "folder": str(folder or self._root),
                "has_transcript": has_transcript, "existing": existing, "has_note": model in existing}

    # ── 설정 서랍: 키 저장 ──────────────────────────────────────
    def save_key(self, provider: str, key: str) -> dict[str, Any]:
        """명령줄 set-key 와 같은 파일·같은 칸에 저장한다. 저장한 키는 돌려보내지 않는다."""
        field = KEY_FIELDS.get(provider)
        if field is None:
            return {"ok": False, "error": "키를 넣을 수 없는 모델이에요."}
        key = (key or "").strip()
        if not key:
            return {"ok": False, "error": "키가 비어 있어요."}
        if len(key) < 8 or any(c.isspace() for c in key):
            return {"ok": False, "error": "키 모양이 맞지 않아요. 복사한 키를 그대로 붙여 넣어 주세요."}
        try:
            save_settings(replace(load_settings(self._settings_file), **{field: key}), self._settings_file)
        except OSError as e:
            return {"ok": False, "error": f"설정 파일에 쓰지 못했어요: {e.strerror or e}"}
        return {"ok": True, "keys": self._key_state()}

    # ── 도우미 ──────────────────────────────────────────────────
    def _settings(self) -> Settings:
        return with_env_keys(load_settings(self._settings_file), self._environ)

    def _key_state(self) -> dict[str, dict[str, Any]]:
        saved = load_settings(self._settings_file)
        merged = with_env_keys(saved, self._environ)
        out = {}
        for provider, field in KEY_FIELDS.items():
            value = getattr(merged, field)
            out[provider] = {"set": bool(value), "masked": mask_secret(value),
                             "from_env": bool(value) and not getattr(saved, field)}
        return out

    def _folder(self, title: str) -> Path:
        return self._root / safe_folder_name(title)

    def _file_info(self, kind: str, path: Path) -> dict[str, Any]:
        base = {"path": str(path), "name": path.name}
        if not path.is_file():
            return {**base, "ok": False, "error": "파일을 찾을 수 없어요."}
        size = _fmt_size(path.stat().st_size)
        if kind == "audio":
            if path.suffix.lower() not in AUDIO_EXTS:
                return {**base, "ok": False, "error": "m4a·mp3·wav 같은 녹음 파일만 넣을 수 있어요."}
            try:
                seconds = self._audio_duration(path)
            except stt.SttError as e:
                return {**base, "ok": False, "error": str(e)}
            length = f"{_fmt_duration(seconds)} · " if seconds else ""
            return {**base, "ok": True, "info": f"{length}{size}"}
        if path.suffix.lower() != ".pdf":
            return {**base, "ok": False, "error": "PDF 파일만 넣을 수 있어요."}
        try:
            doc = load_pdf(path)
        except PdfError as e:
            return {**base, "ok": False, "error": str(e)}
        self._pdf = path
        warn = "" if doc.has_text else "글자가 없는 스캔본이라 쪽수 대조는 건너뛰어요"
        return {**base, "ok": True, "info": f"{doc.count}쪽 · {size}", "pages": doc.count, "warn": warn}


def _request(params: dict[str, Any]) -> dict[str, Any]:
    """JS 에서 온 값을 다듬는다(모르는 모델·받아쓰기 방식은 버린다)."""
    p = params or {}
    audio, pdf = (str(p.get(k) or "").strip() for k in ("audio", "pdf"))
    return {
        "title": str(p.get("title") or "").strip(),
        "audio": Path(audio) if audio else None,
        "pdf": Path(pdf) if pdf else None,
        "stt": p.get("stt") if p.get("stt") in ("local", "groq") else "local",
        "model": p.get("model") if p.get("model") in MODELS else "",
    }


def _fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{max(1, n // 1024)} KB"


def _fmt_duration(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}시간 {m}분"
    return f"{m}분 {sec}초" if m else f"{sec}초"
