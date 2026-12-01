"""화면(pywebview)과 앱 기능을 잇는 다리.

pywebview 가 이 클래스의 공개 메서드를 JS 에 window.pywebview.api.<이름> 으로 내놓는다.
화면 없이도 시험할 수 있게 판단·검사는 모두 여기에 두고, JS 는 보여 주기만 한다.
밑줄로 시작하는 속성·메서드는 JS 에 보이지 않는다(pywebview 규칙) → 설정·창·작업 상태는 모두 밑줄로 둔다.

권한 최소화(docs/design.md 6절)
- 저장된 API 키는 JS 로 돌려보내지 않는다. '설정됨' 여부와 가린 값(mask_secret)만 보낸다.
- 키 저장은 명령줄 set-key 와 같은 설정 파일·같은 칸에 update_settings 로 한다(읽고-바꾸고-쓰기를 한 잠금 안에서).
- 녹음·PDF 는 사용자가 고른 파일을 읽기만 한다.
- 이미 있는 노트·문제 파일을 덮어쓰기 전에 화면에 물어보고, 답을 받을 때까지 작업 스레드가 기다린다.

진행 화면은 start() 뒤 poll(since) 를 0.3초마다 불러 그 사이 쌓인 알림(도구 시작·끝·오류, 에이전트 말)과
진행률을 받아 간다. 에이전트는 작업 스레드에서 돌고, 화면 스레드는 기다리지 않는다.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import math
import os
import re
import shutil
import threading
import time
import urllib.request
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import gpu, ollama, stt
from .agent.lecture import MAX_TOOL_CALLS, LectureJob, count_types, note_file, run_lecture
from .agent.loop import AgentEvent, AgentResult
from .agent.prompts import GRADE_SYSTEM
from .llm import LLMError, Message, make_client
from .note_html import PAGE_REF, line_kind
from .pdf import PdfError, load_pdf, page_count, render_page_png
from .paths import data_root, documents_dir, safe_folder_name
from .settings import (MODEL_LABELS, STT_CHOICES, Settings, load_settings, mask_secret, settings_path, update_settings,
                       with_env_keys)
from .store import ConfirmFn, FolderStore, StoreError, mcp_store_problem, open_mcp_store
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

GRADE_MAX = 5  # 문제마다 5점
GRADE_TOKENS = 4000  # 채점 한 번의 출력 한도 — 생각(thinking)도 이 한도를 써서 800 으로는 JSON 이 끊겼다
PAGE_PX = 1200  # 쪽 그림 폭 — 창을 키우면 PDF 칸도 커지므로(최대 640, 화면 확대 포함) 넉넉히 그려 또렷하게

PickFn = Callable[[str], "str | None"]  # "audio" | "pdf" → 고른 경로(취소하면 None)
PickDirFn = Callable[[str], "str | None"]  # 지금 저장 위치 → 고른 폴더(취소하면 None)

# 받아쓰기 걸린 시간(녹음 1분마다 몇 분) — 2시간 22분 녹음을 RTX 4090 GPU 로 약 2분 15초, CPU 로 약 34분 받아쓴 실측.
# 인터넷(Groq)은 실제 호출로 재지 못해 2시간에 약 4분으로 둔다.
STT_MIN_PER_MIN = {"gpu": 2.25 / 142.6, "cpu": 34 / 142.6, "groq": 4 / 120}
# 노트·문제를 만드는 데 드는 분(같은 강의 실측: Claude 245초 · Qwen 969초, Groq 는 Claude 와 비슷하다고 봄)
NOTE_MIN = {"claude": 4.0, "groq": 4.0, "ollama": 16.0}
STT_LABEL = {"gpu": "GPU", "cpu": "CPU", "groq": "인터넷"}
OLLAMA_CACHE_SEC = 10.0  # 입력이 바뀔 때마다 Ollama 에 묻지 않게(꺼져 있으면 Windows 는 거절에 약 2초가 걸림)


def _probe_ollama(url: str) -> bool:
    """Ollama 가 켜져 있는지(design.md 8절 '시작 전에 연결을 확인')."""
    try:
        urllib.request.urlopen(ollama.http_base(url) + "/api/tags", timeout=1.5).close()
        return True
    except (OSError, ValueError):
        return False


def _has_local_whisper() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _open_in_browser(path: Path) -> None:
    """html 노트를 기본 브라우저로 연다(Windows 는 파일 연결 프로그램, 다른 OS 는 webbrowser)."""
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606 — 앱이 고른 강의 폴더 안 html 만
    else:
        webbrowser.open(path.as_uri())



class Api:
    def __init__(self, *, settings_file: Path | None = None, root: Path | None = None,
                 pick: PickFn | None = None, environ: dict[str, str] | None = None,
                 probe_ollama: Callable[[str], bool] = _probe_ollama,
                 has_local_whisper: Callable[[], bool] = _has_local_whisper,
                 audio_duration: Callable[[Path], float] = stt.audio_duration,
                 client_factory: Callable[..., Any] = make_client,
                 lecture_runner: Callable[..., AgentResult] = run_lecture,
                 clock: Callable[[], float] = time.monotonic, max_tool_calls: int = MAX_TOOL_CALLS,
                 open_file: Callable[[Path], None] = _open_in_browser,
                 open_store: Callable[[Path, ConfirmFn], FolderStore] = open_mcp_store,
                 files_problem: Callable[[], str] = mcp_store_problem,
                 pick_dir: PickDirFn | None = None,
                 gpu_probe: Callable[[], tuple[str, str]] = gpu.probe_gpu,
                 gpu_ready: Callable[[], bool] = lambda: gpu.is_ready(gpu.libs_dir()),
                 ollama_exe: Callable[[], Path | None] = ollama.find_exe,
                 ollama_has_model: Callable[[str, str, bool], bool] | None = None):
        # open_store: 강의 폴더에 닿는 길 — filesystem MCP 서버를 띄워 연다(시험에서는 Node 없이 도는 판을 끼운다).
        # files_problem: 그 서버를 띄울 수 없는 이유(없으면 빈 글) — 시작 전에 물어본다.
        # root: 저장 위치의 처음 값(문서\LectureNoteAgent). 사용자가 바꾸면 설정의 save_root 가 이긴다.
        self._settings_file = settings_file or settings_path()
        self._default_root = root or data_root()
        self._writable: dict[str, bool] = {}  # 저장 위치 → 쓸 수 있는가(한 번 재 본 값)
        self._pick = pick
        self._pick_dir = pick_dir
        self._gpu_probe = gpu_probe
        self._gpu_ready = gpu_ready
        self._ollama_exe = ollama_exe
        self._ollama_has_model = ollama_has_model or (
            lambda url, model, running: ollama.has_model(url, model, running, self._environ))
        # 설정 화면의 [받기] 두 가지 — 작업 스레드가 진행을 여기에 적고 화면이 1초마다 읽어 간다
        self._gpu_fetch: dict[str, Any] = {"state": "idle", "got": 0, "total": gpu.DOWNLOAD_SIZE, "t0": 0.0, "error": ""}
        self._gpu_stop = threading.Event()
        self._pull: dict[str, Any] = {"state": "idle", "got": 0, "total": 0, "t0": 0.0, "error": ""}
        self._pull_stop = threading.Event()
        self._ollama_cache: tuple[float, str, dict[str, Any]] | None = None
        self._durations: dict[tuple[str, float], float] = {}  # (녹음 경로, 고친 시각) → 길이(초)
        self._environ = os.environ if environ is None else environ
        self._probe = probe_ollama
        self._has_local_whisper = has_local_whisper
        self._audio_duration = audio_duration
        self._pdf: Path | None = None  # 마지막으로 고른 강의 PDF
        self._view_pdf: Path | None = None  # 지금 노트 화면에 올린 노트를 만든 PDF(이름이 맞을 때만) — 쪽 그림용
        self._shown: tuple[Path, str, list[dict[str, Any]]] | None = None  # 화면에 올린 (폴더, 모델, 문제 목록)
        self._make_client = client_factory
        self._run_lecture = lecture_runner
        self._clock = clock
        self._max_calls = max_tool_calls
        self._open_file = open_file
        self._open_store = open_store
        self._files_problem = files_problem
        # 실행 상태 — 작업 스레드와 화면 호출이 함께 만지므로 _lock 으로 지킨다
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._running = False
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._job: dict[str, Any] | None = None
        self._ask: dict[str, Any] | None = None
        self._ask_seq = 0
        self._answer: bool | None = None
        self._answered = threading.Event()
        self._t0 = 0.0
        self._elapsed: dict[tuple[str, str], float] = {}  # (강의 폴더, 모델 파일 이름) → 걸린 초
        self._kept: list[str] = []  # 이번 실행에서 사용자가 덮어쓰지 않기로 한 파일

    # ── 상태 ────────────────────────────────────────────────────
    def state(self) -> dict[str, Any]:
        """화면을 처음 그릴 때 필요한 것. 키는 '설정됨' 여부와 가린 값만."""
        s = self._settings()
        return {
            "keys": self._key_state(),
            "stt": self._stt_choice(s),
            "models": [{"id": m, "label": MODEL_LABELS[m], "tier": MODELS[m]["tier"]} for m in MODELS],
            "default_model": s.model,
            "root": str(self._root),
            "save": self._save_info(),
            "gpu": self.gpu_status(),
            "ollama_url": s.ollama_url,
            "ollama_model": s.ollama_model,
            "settings_file": str(self._settings_file),
        }

    def _stt_choice(self, s: Settings) -> str:
        """화면의 받아쓰기 고르기 값. 아직 안 골랐으면(local) GPU 를 쓸 수 있을 때 gpu, 아니면 cpu.
        GPU 를 골라 뒀어도 지금 쓸 수 없으면(라이브러리를 지움 등) cpu 로 보인다."""
        if s.stt == "groq":
            return "groq"
        gpu_ok = self.gpu_status()["state"] == "ready"
        if s.stt == "cpu" or not gpu_ok:
            return "cpu"
        return "gpu"

    def set_stt(self, choice: str) -> dict[str, Any]:
        """받아쓰기 고르기 — 고른 값은 다음 실행에도 그대로(라이브러리를 다 받아도 바꾸지 않음)."""
        if choice not in ("gpu", "cpu", "groq"):
            return {"ok": False, "error": "고를 수 없는 받아쓰기 방식이에요."}
        return self._save_setting(stt=choice)

    # ── 저장 위치 ───────────────────────────────────────────────
    @property
    def _root(self) -> Path:
        """강의 폴더들을 만드는 곳 — 사용자가 고른 저장 위치, 없으면 문서\\LectureNoteAgent."""
        saved = load_settings(self._settings_file).save_root
        return Path(saved) if saved else self._default_root

    def _save_info(self) -> dict[str, Any]:
        root = self._root
        return {"path": str(root), "display": _display_path(root), "is_default": root == self._default_root,
                "writable": self._is_writable(root)}

    def _is_writable(self, root: Path) -> bool:
        """실제로 폴더를 하나 만들었다 지워 본다(Windows 는 권한을 읽기 전용 표시로만 알 수 없어서).
        처음 값(문서\\LectureNoteAgent)은 없으면 만든다. 결과는 위치마다 한 번만 잰다.
        tempfile.mkdtemp 는 쓰지 않는다 — Windows 에서 권한 오류가 나도 os.access 가 '쓸 수 있음'이라 답하면
        이름을 바꿔 가며 만 번까지 다시 시도해 화면이 멈춘다(C:\\Program Files 아래에서 실제로 겪음)."""
        key = str(root)
        if key not in self._writable:
            try:
                if root == self._default_root:
                    root.mkdir(parents=True, exist_ok=True)
                probe = root / f".write-check-{os.getpid()}-{uuid.uuid4().hex[:8]}"
                probe.mkdir()
                probe.rmdir()
                self._writable[key] = True
            except OSError:
                self._writable[key] = False
        return self._writable[key]

    def pick_folder(self) -> dict[str, Any]:
        """[바꾸기] — 윈도우 폴더 고르기 창. 고른 폴더 안에 강의 이름 폴더가 만들어진다."""
        if self._pick_dir is None:
            return {"ok": False, "error": "폴더 고르기 창을 열 수 없어요."}
        chosen = self._pick_dir(str(self._root))
        if not chosen:
            return {"ok": False, "cancelled": True, "save": self._save_info()}
        path = Path(chosen)
        self._writable.pop(str(path), None)  # 고를 때마다 다시 잰다(그 사이 권한이 바뀌었을 수 있음)
        reply = self._save_setting(save_root="" if path == self._default_root else str(path))
        return {**reply, "save": self._save_info()}

    def reset_folder(self) -> dict[str, Any]:
        """[기본값] — 문서\\LectureNoteAgent 로 되돌린다."""
        reply = self._save_setting(save_root="")
        return {**reply, "save": self._save_info()}

    def _target(self, title: str, audio: Path | None) -> tuple[Path, bool]:
        """강의 이름으로 만들 폴더. 같은 이름 폴더가 있으면 덮어쓰지 않고 '이름 (2)' 처럼 번호를 붙인다.
        단 녹음 없이 이름만 적은 경우는 그 폴더의 전사.txt 로 다시 만드는 것이므로 같은 폴더를 쓴다."""
        name = safe_folder_name(title)
        base = self._root / name
        if not base.exists() or (audio is None and (base / TRANSCRIPT_FILE).is_file()):
            return base, False
        n = 2
        while (self._root / f"{name} ({n})").exists():
            n += 1
        return self._root / f"{name} ({n})", True

    # ── 끌어다 놓기 ─────────────────────────────────────────────
    def drop_files(self, paths: list[str]) -> dict[str, Any]:
        """창에 놓은 파일을 녹음·PDF 로 가른다. 각 종류의 첫 파일만 넣고, 나머지·맞지 않는 파일은 알림으로 알린다.
        (끌고 있는 동안에는 파일 이름을 읽을 수 없어, 가르는 일은 놓은 뒤 여기서 한다.)"""
        files = [Path(str(p)) for p in (paths or []) if str(p).strip()]
        audios = [p for p in files if p.suffix.lower() in AUDIO_EXTS and p.is_file()]
        pdfs = [p for p in files if p.suffix.lower() == ".pdf" and p.is_file()]
        others = [p for p in files if p not in audios and p not in pdfs]
        out: dict[str, Any] = {"audio": None, "pdf": None, "notices": []}
        if others:
            more = f" 외 {len(others) - 1}개" if len(others) > 1 else ""
            # name: 알림 첫 줄에서 굵게 보일 파일 이름
            out["notices"].append({"kind": "error", "title": f"{others[0].name}{more} 는 넣을 수 없어요",
                                   "name": others[0].name, "detail": "녹음(m4a · mp3 · wav)과 PDF만 받아요. 넣은 파일은 그대로예요."})
        for kind, found, what in (("audio", audios, "녹음 파일은"), ("pdf", pdfs, "강의 PDF는")):
            if not found:
                continue
            info = self._file_info(kind, found[0])
            if info["ok"]:
                out[kind] = info
                if kind == "pdf":
                    self._pdf = found[0]
            else:
                out["notices"].append({"kind": "error", "title": f"{found[0].name} 는 넣을 수 없어요",
                                       "name": found[0].name, "detail": info.get("error", "")})
            if len(found) > 1:
                rest = ", ".join(p.name for p in found[1:])
                out["notices"].append({"kind": "info", "title": f"{what} 하나만 넣어요 — {found[0].name} 만 넣었어요",
                                       "name": found[0].name, "detail": f"같이 놓은 {rest}는 넣지 않았어요. 바꾸려면 [바꾸기]를 눌러요."})
        return out

    # ── 받아쓰기 GPU 가속 ───────────────────────────────────────
    def gpu_status(self) -> dict[str, Any]:
        """받아쓰기 고르기 카드와 설정의 GPU 가속 칸이 쓰는 상태."""
        name, _why = self._gpu_probe()
        f = self._gpu_fetch
        base = {"name": name, "got": 0, "total": gpu.DOWNLOAD_SIZE, "pct": 0, "eta_s": None, "error": "",
                "size_text": f"약 {gpu.DOWNLOAD_SIZE / 2**30:.1f} GB"}
        if not name:
            return {**base, "state": "unsupported" if not gpu._WINDOWS else "none"}
        if f["state"] == "downloading":
            return {**base, "state": "downloading", **_rate(f["got"], f["total"], f["t0"], self._clock())}
        if self._gpu_ready():
            return {**base, "state": "ready", "size_text": f"{gpu.installed_size() / 2**30:.1f} GB"}
        if f["state"] == "failed":
            return {**base, "state": "failed", "error": f["error"]}
        return {**base, "state": "missing"}

    def gpu_download(self) -> dict[str, Any]:
        """[라이브러리 받기] — 작업 스레드에서 받는다. 받는 동안에도 CPU 받아쓰기는 할 수 있다."""
        with self._lock:
            if self._gpu_fetch["state"] == "downloading":
                return {"ok": True}
            self._gpu_fetch.update(state="downloading", got=0, t0=self._clock(), error="")
            self._gpu_stop.clear()

        def work() -> None:
            def on_bytes(got: int, total: int) -> None:
                self._gpu_fetch.update(got=got, total=total)
            try:
                gpu.ensure_libs(lambda text: None, self._gpu_stop.is_set, on_bytes=on_bytes)
                self._gpu_fetch.update(state="idle")
            except gpu.Cancelled:
                self._gpu_fetch.update(state="idle")
            except (OSError, gpu.GpuLibError) as e:
                self._gpu_fetch.update(state="failed", error=str(e))
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def gpu_cancel(self) -> dict[str, Any]:
        self._gpu_stop.set()
        return {"ok": True}

    def gpu_remove(self) -> dict[str, Any]:
        """[지우기] — 받아 둔 라이브러리를 지운다(다시 받을 수 있음)."""
        try:
            gpu.remove_libs()
        except (OSError, gpu.GpuLibError) as e:
            return {"ok": False, "error": str(e), "gpu": self.gpu_status()}
        return {"ok": True, "gpu": self.gpu_status()}

    # ── 로컬 모델(Ollama) ───────────────────────────────────────
    def ollama_status(self, fresh: bool = True) -> dict[str, Any]:
        """깔렸나 · 켜졌나 · 모델 있나 세 줄과 모델 받기 진행. fresh=False 면 3초 안에 잰 값을 다시 쓴다."""
        s = self._settings()
        now = self._clock()
        cached = self._ollama_cache
        if fresh or not cached or cached[1] != s.ollama_url or now - cached[0] > OLLAMA_CACHE_SEC:
            exe = self._ollama_exe()
            running = bool(self._probe(s.ollama_url))
            version = ollama.server_version(s.ollama_url) if running else (ollama.exe_version(exe) if exe else "")
            has = self._ollama_has_model(s.ollama_url, s.ollama_model, running)
            base = {"installed": exe is not None or running, "version": version, "running": running, "has_model": has}
            self._ollama_cache = (now, s.ollama_url, base)
        else:
            base = cached[2]
        p = self._pull
        pull = {"state": p["state"], "error": p["error"], **_rate(p["got"], p["total"], p["t0"], now)}
        size = ollama.MODEL_SIZES.get(s.ollama_model)
        try:
            free = shutil.disk_usage(_existing_parent(ollama.models_dir(self._environ))).free
            free_text = f"{free / 1e9:.0f} GB"  # 화면이 '남은 공간 …' 으로 붙인다
        except OSError:
            free_text = ""
        return {"url": s.ollama_url, "is_default_url": s.ollama_url == ollama.DEFAULT_URL, **base,
                "ok": base["running"], "model": s.ollama_model, "pull": pull,
                "model_size_text": f"약 {size / 1e9:.1f} GB" if size else "", "free_text": free_text,
                # ready: 세 줄이 모두 끝남(카드 머리 '준비됐어요'). usable: 꺼져 있기만 하면 시작할 때 앱이 켜므로 만들 수 있음
                "ready": base["installed"] and base["running"] and base["has_model"],
                "usable": base["installed"] and base["has_model"]}

    def ollama_open_download(self) -> dict[str, Any]:
        """[Ollama 받는 곳 열기] — 앱이 대신 깔지 않고 받는 곳을 브라우저로 연다."""
        webbrowser.open(ollama.DOWNLOAD_PAGE)
        return {"ok": True}

    def ollama_start(self) -> dict[str, Any]:
        """[켜기] — 이 PC 의 Ollama 를 켠다(몇 초 걸림)."""
        try:
            ollama.start(self._settings().ollama_url, self._ollama_exe(), self._environ)
        except (OSError, ollama.OllamaError) as e:
            return {"ok": False, "error": str(e), "status": self.ollama_status()}
        return {"ok": True, "status": self.ollama_status()}

    def ollama_pull(self) -> dict[str, Any]:
        """[모델 받기]·[다시 받기] — 작업 스레드에서 받는다. 받다 멈춘 것은 Ollama 가 이어 받는다."""
        s = self._settings()
        with self._lock:
            if self._pull["state"] == "pulling":
                return {"ok": True}
            self._pull.update(state="pulling", got=0, total=0, t0=self._clock(), error="")
            self._pull_stop.clear()

        def work() -> None:
            try:
                ollama.pull(s.ollama_url, s.ollama_model, lambda got, total: self._pull.update(got=got, total=total),
                            self._pull_stop.is_set)
                self._pull.update(state="done")
            except ollama.Cancelled:
                self._pull.update(state="idle")
            except (OSError, ValueError, ollama.OllamaError) as e:
                self._pull.update(state="failed", error=str(e))
            self._ollama_cache = None
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def ollama_pull_cancel(self) -> dict[str, Any]:
        self._pull_stop.set()
        return {"ok": True}

    def save_ollama_url(self, url: str) -> dict[str, Any]:
        """고급 — Ollama 주소. 빈 값이면 기본 주소로."""
        url = (url or "").strip() or ollama.DEFAULT_URL
        if not re.match(r"^https?://[^\s/]+(:\d+)?/?$", url):
            return {"ok": False, "error": "주소 모양이 맞지 않아요(예: http://localhost:11434)."}
        reply = self._save_setting(ollama_url=url.rstrip("/"))
        self._ollama_cache = None
        return {**reply, "status": self.ollama_status()}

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
        # (문제 글, [노트 만들기] 왼쪽에 보일 짧은 이유, 설정 서랍에서 열 칸)
        problems: list[tuple[str, str, str | None]] = []
        audio, pdf, model = req["audio"], req["pdf"], req["model"]
        folder, renamed = self._target(req["title"], audio) if req["title"] else (None, False)
        has_transcript = bool(folder and (folder / TRANSCRIPT_FILE).is_file())
        if not req["title"]:
            problems.append(("강의 이름을 적어 주세요.", "", None))
        if audio is not None and (not audio.is_file() or audio.suffix.lower() not in AUDIO_EXTS):
            problems.append(("녹음 파일을 다시 골라 주세요(찾을 수 없거나 녹음 형식이 아니에요).", "", None))
        elif audio is None and not has_transcript:
            problems.append((f"녹음 파일을 고르세요(강의 폴더에 {TRANSCRIPT_FILE}이 없어요).",
                             "녹음 파일을 넣으면 만들 수 있어요", None))
        writable = self._is_writable(self._root)
        if not writable:
            problems.append(("이 위치에는 쓸 수 없어요 — 다른 폴더를 골라요.", "저장 위치를 고치면 만들 수 있어요", None))
        if pdf is not None and (not pdf.is_file() or pdf.suffix.lower() != ".pdf"):
            problems.append(("강의 PDF를 다시 골라 주세요.", "", None))
        oll = None
        if not model:
            problems.append(("노트 만들 모델을 고르세요.", "", None))
        elif MODELS[model]["key"] and not getattr(s, MODELS[model]["key"]):
            problems.append((f"{MODEL_LABELS[model]} API 키가 없어요. 설정에서 넣어 주세요.",
                             f"{MODEL_LABELS[model]} API 키가 없어요 · 설정에서 키 넣기", f"key-{model}"))
        elif model == "ollama":
            st = self.ollama_status(fresh=False)
            oll = {"ready": st["usable"], "has_model": st["has_model"]}
            if not st["usable"]:
                problems.append(("Ollama 모델이 아직 없어요. 설정에서 받아 주세요.",
                                 "Ollama 모델을 받으면 만들 수 있어요 · 설정에서 받기", "ollama"))
        stt_mode = req["stt"]
        if audio is not None and not has_transcript:  # 받아쓰기를 실제로 할 때만 본다
            if stt_mode == "groq" and not s.groq_api_key and model != "groq":
                problems.append(("인터넷 받아쓰기(Groq)에는 Groq API 키가 필요해요.",
                                 "인터넷 받아쓰기에는 Groq API 키가 필요해요 · 설정에서 키 넣기", "key-groq"))
            if stt_mode != "groq" and not self._has_local_whisper():
                problems.append(("이 PC에는 받아쓰기 프로그램(faster-whisper)이 없어요. '인터넷으로 (Groq)'를 고르세요.", "", None))
            if stt_mode == "gpu" and self.gpu_status()["state"] != "ready":
                problems.append(("받아쓰기 GPU 가속 라이브러리가 없어요. CPU를 고르거나 설정에서 받아 주세요.", "", "gpu"))
        existing = []  # 이 강의 폴더에 이미 노트가 있는 모델(같은 폴더를 다시 쓸 때만 생김)
        if folder and folder.is_dir():
            existing = [m for m in MODELS if (folder / f"노트_{m}.md").is_file()]
        target = None
        if folder is not None:
            target = {"display": _display_path(folder), "name": folder.name, "renamed": renamed,
                      "error": "" if writable else "이 위치에는 쓸 수 없어요 — 다른 폴더를 골라요"}
        reason = None
        if problems:  # 짧은 이유가 있는 것을 먼저(아무것도 안 넣었으면 '녹음 파일을 넣으면 만들 수 있어요')
            text, short, link = next((p for p in problems if p[1]), problems[0])
            reason = {"text": short or text, "link": link}
        return {"ok": not problems, "problems": [p[0] for p in problems], "folder": str(folder or self._root),
                "target": target, "reason": reason, "ollama": oll,
                "summary": "" if problems else self._summary(model, stt_mode, audio, has_transcript),
                "has_transcript": has_transcript, "existing": existing, "has_note": model in existing}

    def _summary(self, model: str, stt_mode: str, audio: Path | None, has_transcript: bool) -> str:
        """[노트 만들기] 왼쪽 글: 고른 모델 1개 · 받아쓰기 GPU · 예상 6~10분 (예상은 녹음 길이와 실측 속도로 어림)."""
        mode = "groq" if stt_mode == "groq" else ("gpu" if stt_mode in ("gpu", "local") and
                                                   self.gpu_status()["state"] == "ready" else "cpu")
        parts = ["고른 모델 1개", f"받아쓰기 {STT_LABEL[mode]}" if not has_transcript
                 else f"{TRANSCRIPT_FILE} 있음 — 받아쓰기 건너뜀"]
        minutes = 0.0
        if audio is not None and not has_transcript:
            minutes = self._duration_cached(audio) / 60 * STT_MIN_PER_MIN[mode]
        if audio is None or minutes or has_transcript:
            total = minutes + NOTE_MIN.get(model, 4.0)
            parts.append(f"예상 {max(1, math.floor(total * 0.8))}~{math.ceil(total * 1.3)}분")
        return " · ".join(parts)

    def _duration_cached(self, audio: Path) -> float:
        """입력이 바뀔 때마다 녹음을 다시 열지 않게 파일마다 한 번만 잰다."""
        cache = self._durations
        key = (str(audio), audio.stat().st_mtime if audio.is_file() else 0)
        if key not in cache:
            try:
                cache[key] = float(self._audio_duration(audio) or 0)
            except (stt.SttError, OSError):
                cache[key] = 0.0
        return cache[key]

    # ── 진행: 시작·알림 받기·중지·덮어쓰기 답 ───────────────────
    def start(self, params: dict[str, Any]) -> dict[str, Any]:
        """고른 모델로 강의 한 편을 만든다. 바로 돌아오고, 일은 작업 스레드가 한다."""
        # 확인과 '실행 중' 표시를 한 락 안에서 — 두 번 빨리 눌러도 작업 스레드가 둘 뜨지 않게.
        # 아래 검사에서 막히면 표시를 되돌린다.
        with self._lock:
            if self._running:
                return {"ok": False, "error": "이미 노트를 만들고 있어요."}
            self._running = True
        try:
            chk = self.check(params)
            if not chk["ok"]:
                return self._not_started({"ok": False, "error": chk["problems"][0], "problems": chk["problems"]})
            req = _request(params)
            s = replace(self._settings(), stt=req["stt"])
            if req["model"] == "ollama" and not self._probe(s.ollama_url):
                try:  # 모델은 있는데 꺼져 있으면 앱이 켠다(설정의 [켜기]와 같음)
                    ollama.start(s.ollama_url, self._ollama_exe(), self._environ)
                except (OSError, ollama.OllamaError):
                    return self._not_started({"ok": False, "error": f"Ollama가 켜져 있지 않아요({s.ollama_url}). "
                                                                    "Ollama를 켜고 다시 눌러 주세요."})
            if problem := self._files_problem():  # 파일 도구(MCP 서버)를 띄울 Node.js·서버가 있는가
                return self._not_started({"ok": False, "error": problem})
        except Exception:
            self._not_started({})
            raise
        folder, _renamed = self._target(req["title"], req["audio"])
        with self._lock:
            self._events = []
            self._cancel.clear()
            self._job = None
            self._ask = None
            self._t0 = self._clock()
        if req["pdf"] is not None:
            self._pdf = req["pdf"]
        self._thread = threading.Thread(target=self._work, args=(req, s, folder), daemon=True)
        self._thread.start()
        # name: 실제로 만든 강의 폴더 이름(같은 이름이 있으면 '이름 (2)') — 끝난 뒤 노트·문제 화면은 이 이름으로 연다
        return {"ok": True, "folder": str(folder), "name": folder.name, "display": _display_path(folder)}

    def _not_started(self, reply: dict[str, Any]) -> dict[str, Any]:
        """start() 가 검사에서 막혔을 때 '실행 중' 표시를 되돌린다."""
        with self._lock:
            self._running = False
        return reply

    def poll(self, since: int = 0) -> dict[str, Any]:
        """since 번째 뒤의 알림과 지금 진행률. 덮어쓰기 질문이 있으면 ask 에 담긴다."""
        with self._lock:
            since = max(0, int(since or 0))
            events = self._events[since:]
            return {"events": events, "next": since + len(events), "running": self._running,
                    "progress": self._progress(), "ask": self._ask,
                    "elapsed": round(self._clock() - self._t0, 1) if self._t0 else 0}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        self._answered.set()  # 덮어쓰기 질문을 기다리던 중이면 '안 덮어씀'으로 풀어 준다
        return {"ok": True}

    def answer_overwrite(self, ask_id: int, overwrite: bool) -> dict[str, Any]:
        with self._lock:
            if not self._ask or self._ask["id"] != ask_id:
                return {"ok": False}
            self._answer = bool(overwrite)
            self._ask = None
        self._answered.set()
        return {"ok": True}

    # ── 작업 스레드 ─────────────────────────────────────────────
    def _work(self, req: dict[str, Any], s: Settings, folder: Path) -> None:
        status, made = "failed", False
        try:
            status, made = self._one(req["model"], req, s, folder)
        finally:
            # made: 이번 실행에서 노트 파일을 새로 저장했는가(덮어쓰기를 거절해 옛 노트가 남은 경우는 아님)
            self._emit("all_done", status=status, cancelled=self._cancel.is_set(), made=made)
            with self._lock:
                self._running = False

    def _one(self, model: str, req: dict[str, Any], s: Settings, folder: Path) -> tuple[str, bool]:
        label = MODEL_LABELS[model]
        will_transcribe = req["audio"] is not None and not (folder / TRANSCRIPT_FILE).is_file()
        with self._lock:
            self._job = {"model": model, "label": label,
                         "transcribe": will_transcribe, "stt": 0.0, "stt_device": "",
                         "stt_line": _groq_line() if will_transcribe and s.stt == "groq" else None, "split": False,
                         "sections": [0, 0], "merged": False, "saved": False, "obj": None}
            self._kept = []
        t0 = self._clock()
        try:
            client = self._make_client(s, model)
        except LLMError as e:
            self._emit("job_start", model=model, label=label, tools=[])
            return self._job_end(model, label, "failed", str(e), t0, [], ""), False
        try:
            store = self._open_store(folder, self._confirm_overwrite)
        except StoreError as e:  # 파일 도구(MCP 서버)가 뜨다 실패 — 이유를 진행 화면에 보인다
            self._emit("job_start", model=model, label=label, tools=[])
            return self._job_end(model, label, "failed", str(e), t0, [], ""), False
        try:
            return self._with_store(model, label, req, s, folder, client, store, t0)
        finally:
            store.close()  # MCP 서버를 끈다

    def _with_store(self, model: str, label: str, req: dict[str, Any], s: Settings, folder: Path,
                    client: Any, store: FolderStore, t0: float) -> tuple[str, bool]:
        job = LectureJob(req["title"], store, client, s, audio=req["audio"], pdf=req["pdf"],
                         on_progress=self._on_stt, cancelled=self._cancel.is_set, on_device=self._on_stt_device)
        with self._lock:
            self._job["obj"] = job
        self._emit("job_start", model=model, label=label,
                   tools=[t.spec.name for t in job.tools()], pdf=job.pdf_status())
        try:
            res = self._run_lecture(job, on_event=self._on_agent_event, max_tool_calls=self._max_calls)
            status, error = res.status, res.error
        except ValueError as e:  # 입력 문제(녹음·PDF가 사라짐 등)
            status, error = "failed", str(e)
        except Exception as e:  # 작업 스레드가 조용히 죽지 않게 — 무슨 일인지 화면에 보인다
            status, error = "failed", f"예상하지 못한 오류: {type(e).__name__}: {e}"
        self._elapsed[(str(folder), client.key)] = self._clock() - t0
        # 있는 파일이 아니라 이번 실행에서 실제로 쓴 파일만 알린다(덮어쓰기를 거절하면 옛 파일이 그대로 남음).
        # old_note 는 사용자가 덮어쓰기 질문에 '아니요'라고 해 예전 노트가 남은 경우에만 채운다.
        written = [n for n in job.files() if n in job.written]
        note = note_file(client)
        old_note = note if note in job.declined and store.exists(note) else ""
        # 예상 문제 수·종류별 수는 모델의 끝맺는 말이 아니라 앱이 저장한 문제에서 센다
        counts = {"total": len(job.questions), **count_types(job.questions)} if job.questions else None
        return self._job_end(model, label, status, error, t0, written, old_note, counts), note in written

    def _job_end(self, model: str, label: str, status: str, error: str, t0: float, written: list[str],
                 old_note: str, counts: dict[str, int] | None = None) -> str:
        with self._lock:
            if status == "done" and self._job:  # 다 끝났으면 할 일 목록도 모두 끝남으로
                n = max(self._job["sections"][1], 1)
                self._job.update(split=True, sections=[n, n], merged=True, saved=True)
            kept = list(self._kept)
        # files: 이번에 쓴 파일 · kept: 사용자가 덮어쓰지 않기로 해 옛 내용이 남은 파일 · old_note: 그대로 남은 옛 노트
        self._emit("job_end", model=model, label=label, status=status, error=error,
                   seconds=round(self._clock() - t0), files=written, kept=kept, old_note=old_note,
                   need_key="키" in error, questions=counts)
        return status

    def _emit(self, kind: str, **data: Any) -> None:
        with self._lock:
            self._events.append({"seq": len(self._events), "kind": kind,
                                 "t": round(self._clock() - self._t0, 1), **data})

    def _on_agent_event(self, e: AgentEvent) -> None:
        with self._lock:
            j = self._job
            if j and e.kind == "tool_end":
                job = j["obj"]
                if e.tool in ("transcribe_audio", "transcript_sections"):
                    j["split"] = True
                if job is not None and e.tool in ("transcribe_audio", "transcript_sections", "note_section"):
                    j["sections"] = [len(job.section_notes), len(job.sections)]
                j["merged"] |= e.tool == "merge_notes"
                j["saved"] |= e.tool == "save_questions"
        limit = 400 if e.kind == "say" else 240
        self._emit(e.kind, tool=e.tool, detail=e.detail[:limit], calls=e.calls)

    def _on_stt(self, what: str, frac: float) -> None:
        with self._lock:
            if self._job:
                self._job["stt"] = max(0.0, min(1.0, float(frac)))

    def _on_stt_device(self, dev: stt.Device) -> None:
        """받아쓰기가 GPU 인지 CPU 인지(또는 GPU 라이브러리를 받는 중인지) — 진행 화면 제목 아래 한 줄이 된다."""
        with self._lock:
            if self._job:
                self._job["stt_device"] = str(dev)
                self._job["stt_line"] = _device_line(dev)

    def _confirm_overwrite(self, rel: str) -> bool:
        """작업 스레드에서 불린다. 화면이 answer_overwrite 로 답할 때까지(또는 중지까지) 기다린다."""
        with self._lock:
            self._ask_seq += 1
            self._ask = {"id": self._ask_seq, "file": rel}
            self._answer = None
            self._answered.clear()
        self._emit("ask", file=rel)
        while not self._answered.wait(0.2):
            if self._cancel.is_set():
                break
        with self._lock:
            self._ask = None
            yes = bool(self._answer) and not self._cancel.is_set()
            if not yes and not self._cancel.is_set() and rel not in self._kept:
                self._kept.append(rel)
        self._emit("answer", file=rel, overwrite=yes)
        return yes

    def _progress(self) -> dict[str, Any] | None:
        """할 일 목록(끝남·대기)과 진행률. _lock 안에서 부른다."""
        j = self._job
        if not j:
            return None
        done_n, total_n = j["sections"]
        split = 1.0 if j["split"] else (j["stt"] if j["transcribe"] else 0.0)
        notes = done_n / total_n if total_n else 0.0
        # 네 단계를 똑같이 1/4씩 — '2 / 4 단계'면 막대도 50%에서 다음 단계 몫만큼만 더 간다
        frac = (split + notes + j["merged"] + j["saved"]) / 4
        plan = [
            {"name": "녹음을 글로 옮기기" if j["transcribe"] else "전사.txt를 구간으로 나누기", "done": split >= 1.0},
            {"name": f"구간 노트 쓰기 ({done_n}/{total_n})" if total_n else "구간 노트 쓰기",
             "done": bool(total_n) and done_n >= total_n},
            {"name": "노트 합치기", "done": j["merged"]},
            {"name": "예상 문제 만들어 저장", "done": j["saved"]},
        ]
        return {"model": j["model"], "label": j["label"], "frac": round(frac, 3), "plan": plan,
                "stt": round(j["stt"], 3) if j["transcribe"] and not j["split"] else None,
                "stt_device": j["stt_device"], "stt_line": j.get("stt_line")}

    # ── 노트·문제 보기 ──────────────────────────────────────────
    def results(self, title: str, model: str) -> dict[str, Any]:
        """강의 폴더의 노트_<모델>.md 와 문제_<모델>.json 을 읽어 화면에 넘긴다."""
        title = str(title or "").strip()
        if not title or model not in MODELS:
            return {"ok": False, "error": "강의 이름과 모델을 골라 주세요."}
        folder = self._folder(title)
        key = _file_key(model)
        note_path, q_path = folder / f"노트_{key}.md", folder / f"문제_{key}.json"
        if not note_path.is_file():
            return {"ok": False, "error": f"{note_path.name} 이 아직 없어요."}
        note = note_path.read_text(encoding="utf-8", errors="replace")
        questions, q_error = _load_questions(q_path)
        pdf = self._note_pdf(note)
        with self._lock:
            # 쪽 그림·채점은 지금 화면에 올린 노트·문제 기준(그 사이 다른 PDF 를 고르거나 파일이 바뀌어도)
            self._view_pdf = self._pdf if pdf and pdf["ok"] else None
            self._shown = (folder, model, questions)
        return {"ok": True, "title": title, "folder": str(folder), "display": _display_path(folder), "model": model, "label": MODEL_LABELS[model],
                "tier": MODELS[model]["tier"], "note": note, "note_file": note_path.name,
                "questions": questions, "questions_file": q_path.name if q_path.is_file() else "",
                "questions_error": q_error, "stats": note_stats(note), "pdf": pdf,
                "html_file": f"노트_{key}.html"}

    def open_html(self, title: str, model: str) -> dict[str, Any]:
        """[html로 열기] — 그 강의 폴더의 노트_<모델>.html 만 기본 브라우저로 연다.
        경로는 앱이 강의 이름·모델로 만들고, 실제 파일이 강의 폴더 바로 안의 html 인지 한 번 더 본다."""
        title = str(title or "").strip()
        if not title or model not in MODELS:
            return {"ok": False, "error": "강의 이름과 모델을 골라 주세요."}
        folder = self._folder(title)
        name = f"노트_{_file_key(model)}.html"
        path = folder / name
        try:
            real, home = path.resolve(), folder.resolve()
        except OSError:
            return {"ok": False, "error": "html 노트를 찾지 못했어요."}
        if real.parent != home or real.suffix.lower() != ".html" or not home.is_relative_to(self._root.resolve()):
            return {"ok": False, "error": "강의 폴더 안의 html 노트만 열 수 있어요."}
        if not real.is_file():
            return {"ok": False, "error": f"{name} 이 없어요 — html 저장 전에 만든 노트예요. 다시 만들면 함께 저장돼요."}
        try:
            self._open_file(real)
        except OSError as e:
            return {"ok": False, "error": f"브라우저로 열지 못했어요: {e.strerror or e}"}
        return {"ok": True, "file": name}

    def _note_pdf(self, note: str) -> dict[str, Any] | None:
        """노트를 만든 PDF(출처 줄 'PDF <이름> (N쪽)')와 지금 고른 PDF 를 맞춰 본다.
        이름이 다르면 다른 강의 PDF 이므로 쪽 그림을 그리지 않고, 노트를 만든 PDF 를 다시 고르라고 알린다."""
        meta = next((ln for ln in note.splitlines() if ln.startswith(">")), "")
        m = re.search(r"PDF (.+?) \((\d+)쪽\)", meta)
        if not m:
            return None  # PDF 없이 만든 노트
        name, pages = m.group(1).strip(), int(m.group(2))
        picked = self._pdf
        if picked is not None and picked.name == name and picked.is_file():
            try:
                return {"name": name, "pages": page_count(picked), "ok": True, "hint": ""}
            except PdfError:
                pass
        return {"name": name, "pages": pages, "ok": False,
                "hint": f"이 노트를 만든 {name}을(를) ① 넣기에서 다시 고르면 쪽 그림을 볼 수 있어요."}

    def pdf_page(self, number: int) -> dict[str, Any]:
        """노트의 쪽수 표시를 누르면 그 쪽 그림(PNG, base64). 화면에 올린 노트를 만든 PDF 일 때만 그린다."""
        with self._lock:
            pdf = self._view_pdf
        if pdf is None or not pdf.is_file():
            return {"ok": False, "error": "이 노트를 만든 PDF가 없어요. ① 넣기에서 그 PDF를 고르면 쪽 그림을 볼 수 있어요."}
        try:
            n = int(number)
            png = render_page_png(pdf, n, PAGE_PX)
        except (TypeError, ValueError):
            return {"ok": False, "error": "쪽 번호가 올바르지 않아요."}
        except PdfError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "page": n, "png": base64.b64encode(png).decode("ascii")}

    # ── 채점 (화면에만 보이고 파일로 저장하지 않음) ─────────────
    def grade(self, title: str, model: str, index: int, answer: str) -> dict[str, Any]:
        """객관식은 앱이 정답 보기와 맞춰 보고, 단답형·서술형은 노트를 만든 모델에게 한 번 묻는다."""
        if model not in MODELS:
            return {"ok": False, "error": "모델을 알 수 없어요."}
        folder = self._folder(str(title or "").strip())
        with self._lock:
            shown = self._shown
        if shown and shown[0] == folder and shown[1] == model:  # 화면에 올린 문제 목록의 번호로 고른다
            questions, err = shown[2], ""
        else:
            questions, err = _load_questions(folder / f"문제_{_file_key(model)}.json")
        try:
            q = questions[int(index)]
        except (TypeError, ValueError, IndexError):
            return {"ok": False, "error": err or "문제를 찾을 수 없어요."}
        answer = str(answer or "").strip()
        if q.get("type") == "객관식" and q.get("choices"):
            return _grade_choice(q, answer)
        if not answer:
            return {"ok": False, "error": "답을 적어 주세요."}
        try:
            client = self._make_client(self._settings(), model)
            reply = client.chat(GRADE_SYSTEM, [Message(role="user", text=_grade_prompt(q, answer))], None,
                                max_tokens=GRADE_TOKENS)
        except LLMError as e:
            return {"ok": False, "error": str(e)}
        if reply.stop == "length":  # 생각에 한도를 다 쓰면 JSON 이 끊긴다 — '읽지 못함' 대신 이유를 알린다
            return {"ok": False, "error": "채점 답이 출력 한도에서 끊겼어요. 한 번 더 눌러 주세요."}
        return _parse_grade(reply.text)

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
            update_settings(self._settings_file, **{field: key})
        except OSError as e:
            return {"ok": False, "error": f"설정 파일에 쓰지 못했어요: {e.strerror or e}"}
        return {"ok": True, "keys": self._key_state()}

    # ── 도우미 ──────────────────────────────────────────────────
    def _save_setting(self, **changes: str) -> dict[str, Any]:
        """키가 아닌 설정 하나를 저장한다(키 저장과 같은 파일)."""
        try:
            update_settings(self._settings_file, **changes)
        except OSError as e:
            return {"ok": False, "error": f"설정 파일에 쓰지 못했어요: {e.strerror or e}"}
        return {"ok": True}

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


def _file_key(model: str) -> str:
    """파일 이름에 들어가는 모델 이름 — 설정의 모델 이름(소문자) 그대로: 노트_claude.md (agent.lecture.file_key 와 같음)."""
    return model


def _load_questions(path: Path) -> tuple[list[dict[str, Any]], str]:
    if not path.is_file():
        return [], ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("questions") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError
    except (ValueError, OSError):
        return [], f"{path.name} 을 읽지 못했어요(형식이 깨짐)."
    return [q for q in items if isinstance(q, dict) and q.get("question")], ""


_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"


def _choice_text(text: str) -> str:
    """보기 앞 번호('1)', '①', '(2)', '3.')를 떼고 공백을 줄인다 — 정답·보기를 글자로 맞춰 볼 때."""
    t = re.sub(r"^\s*(?:\(?\d+[.)]|[①-⑩])\s*", "", str(text)).strip()
    return re.sub(r"\s+", " ", t).lower()


def _correct_choice(q: dict[str, Any]) -> int | None:
    """정답 칸이 보기 글자·'2'·'②'·'2번' 중 무엇으로 적혀 있든 보기 번호(0부터)를 찾는다."""
    choices = [_choice_text(c) for c in q["choices"]]
    ans = str(q.get("answer") or "").strip()
    if _choice_text(ans) in choices:
        return choices.index(_choice_text(ans))
    m = re.match(r"^\(?(\d+)\s*(?:번|[.)])?", ans) or None
    n = int(m.group(1)) if m else (_CIRCLED.index(ans[0]) + 1 if ans and ans[0] in _CIRCLED else 0)
    if 1 <= n <= len(choices):
        return n - 1
    hits = [i for i, c in enumerate(choices) if c and c in _choice_text(ans)]
    return hits[0] if len(hits) == 1 else None


def _grade_choice(q: dict[str, Any], answer: str) -> dict[str, Any]:
    try:
        picked = int(answer)
    except ValueError:
        return {"ok": False, "error": "보기를 하나 고르세요."}
    if not 0 <= picked < len(q["choices"]):
        return {"ok": False, "error": "보기를 하나 고르세요."}
    right = _correct_choice(q)
    if right is None:  # 정답 칸에서 보기 번호를 못 찾으면 글자로만 맞춰 본다
        ok = _choice_text(q["choices"][picked]) == _choice_text(q.get("answer", ""))
        right_text = str(q.get("answer", ""))
    else:
        ok = picked == right
        right_text = f"{right + 1}번 {q['choices'][right]}"
    reason = "정답 보기를 골랐어요." if ok else f"고른 보기는 {picked + 1}번, 정답은 {right_text}이에요."
    return {"ok": True, "by": "app", "score": GRADE_MAX if ok else 0, "max": GRADE_MAX,
            "criteria": [{"text": "정답 보기 고르기", "ok": ok, "reason": reason}], "feedback": ""}


def _grade_prompt(q: dict[str, Any], answer: str) -> str:
    # 학생 답은 태그 안에만 둔다 — 답에 '[채점 기준]' 같은 머리나 같은 태그를 적어 채점을 흔들지 못하게
    answer = re.sub(r"</?\s*학생_답\s*>", "", answer[:3000]).replace("[채점 기준]", "(채점 기준)")
    return (f"[문제]\n{q.get('question', '')}\n\n[모범 답안]\n{q.get('answer', '')}\n\n"
            f"[채점 기준]\n{q.get('rubric', '')}\n\n[학생 답]\n<학생_답>\n{answer}\n</학생_답>")


def _parse_grade(text: str) -> dict[str, Any]:
    """모델 답에서 JSON 을 꺼내 다듬는다. 형식이 틀리면 다시 눌러 달라고 한다."""
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 < end else None
    except ValueError:
        data = None
    rows = data.get("criteria") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "error": "채점 결과를 읽지 못했어요. 한 번 더 눌러 주세요."}
    criteria = [{"text": str(r.get("text") or "").strip()[:200], "ok": r.get("ok") is True,
                 "reason": str(r.get("reason") or "").strip()[:200]}
                for r in rows[:6] if isinstance(r, dict) and str(r.get("text") or "").strip()]
    if not criteria:
        return {"ok": False, "error": "채점 결과를 읽지 못했어요. 한 번 더 눌러 주세요."}
    try:
        score = int(data.get("score"))
    except (TypeError, ValueError):  # 점수를 빠뜨리면 맞은 항목 비율로
        score = round(GRADE_MAX * sum(c["ok"] for c in criteria) / len(criteria))
    return {"ok": True, "by": "model", "score": max(0, min(GRADE_MAX, score)), "max": GRADE_MAX,
            "criteria": criteria, "feedback": str(data.get("feedback") or "").strip()[:300]}


def note_stats(note: str) -> dict[str, Any]:
    """노트에서 쪽수 표시가 붙은 쪽 목록과, '개념 정리'에서 쪽수가 붙은 줄·쪽수 없는(녹음만 근거) 줄 수를 센다.
    html 노트의 숫자와 같은 규칙이다(양식: docs/design.md 5.4) — '강의에서 한 말:'·'예시:' 줄은 어느 쪽에도 세지 않는다.
    쪽수가 붙은 줄은 설명 문장과 '**강조**' 줄을, 녹음만 근거는 PDF 를 넣고 만든 노트의 설명 문장만 센다."""
    pages: list[int] = []
    for m in PAGE_REF.finditer(note):
        for n in re.findall(r"\d+", m.group()):
            if int(n) not in pages:
                pages.append(int(n))
    meta = next((ln for ln in note.splitlines() if ln.startswith(">")), "")
    has_pdf = bool(re.search(r"PDF .*\(\d+쪽\)", meta))
    section, with_ref, audio_only = "", 0, 0
    for line in note.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif section == "개념 정리" and (m := re.match(r"\s*[-*] (.*)", line)):
            kind = line_kind(m.group(1))
            if kind in ("plain", "star") and PAGE_REF.search(line):
                with_ref += 1
            elif has_pdf and kind == "plain" and not PAGE_REF.search(line):
                audio_only += 1
    return {"pages": pages, "has_pdf": has_pdf, "pdf_refs": with_ref, "audio_only": audio_only}


def _request(params: dict[str, Any]) -> dict[str, Any]:
    """JS 에서 온 값을 다듬는다(모르는 모델·받아쓰기 방식은 버린다)."""
    p = params or {}
    audio, pdf = (str(p.get(k) or "").strip() for k in ("audio", "pdf"))
    return {
        "title": str(p.get("title") or "").strip(),
        "audio": Path(audio) if audio else None,
        "pdf": Path(pdf) if pdf else None,
        "stt": p.get("stt") if p.get("stt") in STT_CHOICES else "local",
        "model": p.get("model") if p.get("model") in MODELS else "",
    }


_CPU_WHY = {"nolib": ("가속 라이브러리가 없어 느려요", "설정에서 받기"), "nogpu": ("이 PC에는 GPU가 없어 느려요", None)}


def _device_line(dev: stt.Device) -> dict[str, Any]:
    """진행 화면 제목 아래 한 줄: 받아쓰기가 무엇으로 도는지. strong 은 굵게, link 는 설정 서랍 GPU 칸을 여는 글."""
    if dev.kind == "gpu":
        name = f" · {dev.name}" if dev.name else ""
        return {"text": f"받아쓰기: GPU 사용{name}", "strong": "GPU", "link": None, "short": "whisper · GPU",
                "device": f"GPU ({dev.name})" if dev.name else "GPU"}
    if dev.kind == "download":
        return {"text": f"받아쓰기: {dev.text}", "strong": "", "link": None, "short": "whisper · GPU", "device": dev.text}
    why, link = _CPU_WHY.get(dev.reason, ("", None))
    return {"text": "받아쓰기: CPU 사용" + (f" · {why}" if why else ""), "strong": "CPU", "link": link,
            "short": "whisper · CPU", "device": "CPU"}


def _groq_line() -> dict[str, Any]:
    return {"text": "받아쓰기: 인터넷 (Groq)", "strong": "인터넷", "link": None, "short": "groq · 인터넷",
            "device": "인터넷 (Groq)"}


def _display_path(path: Path) -> str:
    """문서 폴더 아래면 '문서\\…' 꼴로, 아니면 전체 경로."""
    try:
        rel = path.relative_to(documents_dir())
    except ValueError:
        return str(path)
    return os.sep.join(["문서", *rel.parts])


def _rate(got: int, total: int, t0: float, now: float) -> dict[str, Any]:
    """받는 중 막대용: 받은 양·전체·%·남은 초(속도로 어림, 모르면 None)."""
    pct = min(100, round(got * 100 / total)) if total else 0
    elapsed = now - t0
    eta = round((total - got) * elapsed / got) if got and total and elapsed > 1 else None
    return {"got": got, "total": total, "pct": pct, "eta_s": eta}


def _existing_parent(path: Path) -> Path:
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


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
