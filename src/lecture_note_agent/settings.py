"""앱 설정 (모델 고르기, API 키, 받아쓰기 방식).

- 파일: <설정 폴더>/settings.json (paths.config_dir). 저장소·강의 폴더에는 두지 않는다.
- API 키는 이 파일에만 있고, 로그·화면 표시에는 redacted() 로 가린 값만 쓴다.
- 파일이 깨져 있으면 옆에 .broken 으로 남기고 기본값으로 시작한다(앱이 켜지지 않는 것보다 낫다).
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Literal

from .paths import config_dir

ModelChoice = Literal["claude", "groq", "ollama"]
# local = 내 PC(GPU 가 되면 GPU, 아니면 CPU — 아직 고르지 않은 처음 값), gpu·cpu = 사용자가 고른 장치, groq = 인터넷
SttChoice = Literal["local", "gpu", "cpu", "groq"]
STT_CHOICES = ("local", "gpu", "cpu", "groq")

MODEL_LABELS: dict[str, str] = {"claude": "Claude Haiku 5.5", "groq": "Groq", "ollama": "Ollama Qwen"}


@dataclass(frozen=True)
class Settings:
    model: ModelChoice = "claude"
    stt: SttChoice = "local"

    claude_api_key: str = ""
    claude_model: str = "claude-haiku-5-5"

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_whisper_model: str = "whisper-large-v3-turbo"

    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:8b"

    whisper_local_model: str = "large-v3-turbo"

    # 강의 폴더들을 만드는 곳. 비어 있으면 문서\LectureNoteAgent(paths.data_root)
    save_root: str = ""

    def redacted(self) -> dict:
        """로그·화면용. 키는 앞 6글자만 보이게 가린다."""
        data = asdict(self)
        for key in ("claude_api_key", "groq_api_key"):
            data[key] = mask_secret(data[key])
        return data

    def model_label(self, model: str | None = None) -> str:
        return MODEL_LABELS.get(model or self.model, model or self.model)


def mask_secret(value: str) -> str:
    if not value:
        return ""
    return value[:6] + "•" * 8 if len(value) > 10 else "•" * 8


def settings_path() -> Path:
    return config_dir() / "settings.json"


# 화면의 여러 호출(작업 스레드)이 같은 파일을 동시에 읽고 쓴다. Windows 는 한쪽이 파일을 열고 있으면 바꿔치기·열기를
# '사용 중'으로 거절하므로, 이 프로세스 안의 읽기·쓰기는 한 잠금으로 줄 세운다.
_LOCK = threading.RLock()
_BUSY_RETRIES = 10  # 다른 프로세스(명령줄 등)가 잠깐 쥐고 있을 때 다시 해 보는 횟수(0.05초 간격)


def load_settings(path: Path | None = None) -> Settings:
    path = path or settings_path()
    with _LOCK:
        raw = _read_json(path)
    if raw is None:
        return Settings()
    known = {f.name for f in fields(Settings)}
    # 모르는 키는 버리고(옛 판 설정), 문자열이 아닌 값도 버린다.
    clean = {k: v for k, v in raw.items() if k in known and isinstance(v, str)}
    settings = replace(Settings(), **clean)
    return _validated(settings)


def _read_json(path: Path) -> dict | None:
    """설정 파일 내용. 없으면 None, 내용이 깨졌으면 .broken 으로 남기고 None.
    '사용 중'(PermissionError 등)은 깨진 것이 아니므로 다시 해 보고, 끝내 못 읽으면 OSError 를 그대로 낸다 —
    깨졌다고 보고 기본값으로 덮어쓰면 저장된 API 키가 사라지기 때문이다."""
    for attempt in range(_BUSY_RETRIES):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return None
        except OSError:
            if attempt == _BUSY_RETRIES - 1:
                raise
            time.sleep(0.05)
    try:
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError("설정 파일 최상위가 객체가 아님")
    except ValueError:
        _keep_broken(path)
        return None
    return raw


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """임시 파일에 쓰고 바꿔치기 — 쓰다가 꺼져도 설정이 반쯤 남지 않게."""
    path = path or settings_path()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(settings), fh, ensure_ascii=False, indent=2)
            for attempt in range(_BUSY_RETRIES):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:  # 다른 프로세스가 잠깐 열고 있음
                    if attempt == _BUSY_RETRIES - 1:
                        raise
                    time.sleep(0.05)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def update_settings(path: Path | None = None, **changes: str) -> Settings:
    """읽고-바꾸고-쓰기를 한 번에(그 사이 다른 호출이 끼어 앞 변경을 덮지 않게)."""
    with _LOCK:
        updated = replace(load_settings(path), **changes)
        save_settings(updated, path)
        return updated


ENV_KEYS = {"claude_api_key": "ANTHROPIC_API_KEY", "groq_api_key": "GROQ_API_KEY"}


def with_env_keys(settings: Settings, environ: dict[str, str] | None = None) -> Settings:
    """설정에 키가 비어 있으면 환경 변수(ANTHROPIC_API_KEY·GROQ_API_KEY)에서 채운다.
    메모리에서만 채우고 설정 파일에는 쓰지 않는다(환경 변수 키를 파일로 옮기지 않게)."""
    env = os.environ if environ is None else environ
    filled = {f: env[name].strip() for f, name in ENV_KEYS.items()
              if not getattr(settings, f) and env.get(name, "").strip()}
    return replace(settings, **filled) if filled else settings


def _validated(s: Settings) -> Settings:
    if s.model not in MODEL_LABELS:
        s = replace(s, model="claude")
    if s.stt not in STT_CHOICES:
        s = replace(s, stt="local")
    return s


def _keep_broken(path: Path) -> None:
    try:
        path.replace(path.with_suffix(".json.broken"))
    except OSError:
        pass
