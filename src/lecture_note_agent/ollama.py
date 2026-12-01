"""로컬 모델(Ollama) 준비 — 깔렸나 · 켜졌나 · 모델 있나, 켜기, 모델 받기 (설정 화면의 로컬 모델 칸).

예외 상황
- Ollama 가 안 깔림 → 앱이 대신 깔지 않는다. 화면이 받는 곳(ollama.com)을 브라우저로 연다.
- 꺼져 있음 → 깔린 ollama 로 서버를 켠다. 긴 강의가 잘리지 않게 문맥 길이를 32768 로 준다.
  서버는 앱과 따로 돌아 앱을 닫아도 남는다(다음 실행 때 다시 켜지 않아도 됨).
- 주소가 이 PC 가 아니면(다른 PC 의 Ollama) 켜기는 할 수 없다.
- 꺼져 있을 때도 모델이 있는지는 Ollama 가 모델을 두는 폴더의 목록 파일로 안다.
- 모델 받기 중 중지·끊김·앱 종료 → Ollama 가 받은 조각을 남겨 두므로 다시 받으면 이어 받는다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_URL = "http://localhost:11434"
DOWNLOAD_PAGE = "https://ollama.com/download"
CONTEXT_LENGTH = "32768"
# 받기 전에 보여 줄 크기(Ollama 라이브러리에 적힌 값). 모르는 모델은 크기를 보이지 않는다.
MODEL_SIZES = {"qwen3:8b": 5_200_000_000}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class OllamaError(Exception):
    pass


class Cancelled(Exception):
    pass


def find_exe(environ: dict[str, str] | None = None) -> Path | None:
    """깔린 ollama 실행 파일. PATH 에 없으면 Windows 기본 설치 자리(%LOCALAPPDATA%\\Programs\\Ollama)를 본다."""
    env = os.environ if environ is None else environ
    found = shutil.which("ollama", path=env.get("PATH"))
    if found:
        return Path(found)
    local = env.get("LOCALAPPDATA")
    if local:
        exe = Path(local) / "Programs" / "Ollama" / "ollama.exe"
        if exe.is_file():
            return exe
    return None


def http_base(url: str) -> str:
    """요청을 보낼 주소. 'localhost' 는 127.0.0.1 로 바꾼다 — Windows 는 localhost 를 IPv6(::1)로 먼저 잇는데,
    Ollama 는 기본으로 IPv4(127.0.0.1)에만 열려 있어 거절당한 뒤 IPv4 로 넘어가기까지 요청마다 약 2초를 기다린다."""
    parts = urllib.parse.urlsplit(url.rstrip("/"))
    if parts.hostname == "localhost":
        netloc = "127.0.0.1" + (f":{parts.port}" if parts.port else "")
        parts = parts._replace(netloc=netloc)
    return urllib.parse.urlunsplit(parts)


def _get(url: str, path: str, timeout: float = 1.5) -> Any:
    with urllib.request.urlopen(http_base(url) + path, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def server_version(url: str) -> str:
    """켜져 있으면 서버 판, 꺼져 있거나 닿지 않으면 ''."""
    try:
        return str(_get(url, "/api/version").get("version") or "?")
    except (OSError, ValueError):
        return ""


def exe_version(exe: Path) -> str:
    """꺼져 있을 때 보여 줄 판 — `ollama --version` 의 숫자."""
    try:
        out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"(\d+\.\d+\.\d+)", out.stdout + out.stderr)
    return m.group(1) if m else ""


def models_dir(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    return Path(env["OLLAMA_MODELS"]) if env.get("OLLAMA_MODELS") else Path.home() / ".ollama" / "models"


def _split(model: str) -> tuple[str, str]:
    name, _, tag = model.partition(":")
    return name, tag or "latest"


def has_model(url: str, model: str, running: bool, environ: dict[str, str] | None = None) -> bool:
    """켜져 있으면 서버에 묻고, 꺼져 있으면 모델 목록 파일(manifests)이 있는지 본다."""
    name, tag = _split(model)
    if running:
        try:
            names = {m.get("name") for m in _get(url, "/api/tags").get("models", [])}
            return f"{name}:{tag}" in names or (tag == "latest" and name in names)
        except (OSError, ValueError):
            return False
    return (models_dir(environ) / "manifests" / "registry.ollama.ai" / "library" / name / tag).is_file()


def is_local(url: str) -> bool:
    return (urllib.parse.urlparse(url).hostname or "") in _LOCAL_HOSTS


def start(url: str, exe: Path | None, environ: dict[str, str] | None = None, wait_sec: float = 15.0,
          popen: Callable[..., Any] = subprocess.Popen) -> None:
    """이 PC 의 Ollama 서버를 켠다. 켜질 때까지(최대 wait_sec) 기다린다."""
    if exe is None:
        raise OllamaError("Ollama 가 깔려 있지 않아요.")
    if not is_local(url):
        raise OllamaError("다른 PC 의 Ollama 는 여기서 켤 수 없어요.")
    env = dict(os.environ if environ is None else environ)
    env.setdefault("OLLAMA_CONTEXT_LENGTH", CONTEXT_LENGTH)
    port = urllib.parse.urlparse(url).port
    if port and port != 11434:
        env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    flags = 0
    if sys.platform == "win32":  # 앱 창과 떨어진 프로세스로, 콘솔 창 없이
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    popen([str(exe), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    end = time.monotonic() + wait_sec
    while time.monotonic() < end:
        if server_version(url):
            return
        time.sleep(0.5)
    raise OllamaError("Ollama 가 켜지지 않았어요. Ollama 를 직접 켜 보세요.")


def pull(url: str, model: str, on_bytes: Callable[[int, int], None], cancelled: Callable[[], bool],
         opener: Callable[..., Any] = urllib.request.urlopen) -> None:
    """모델을 받는다. Ollama 가 층(layer)마다 보내는 받은 양을 더해 on_bytes(받은 양, 전체)로 알린다."""
    req = urllib.request.Request(http_base(url) + "/api/pull", method="POST",
                                 data=json.dumps({"model": model, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    layers: dict[str, tuple[int, int]] = {}
    try:
        resp = opener(req, timeout=60)
    except urllib.error.HTTPError as e:
        raise OllamaError(f"모델을 받지 못했어요: {e.code} {e.reason}") from e
    with resp:
        for raw in resp:  # 한 줄에 JSON 하나
            if cancelled():
                raise Cancelled()  # 연결을 끊으면 Ollama 도 받기를 멈춘다(받은 조각은 남음)
            line = raw.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("error"):
                raise OllamaError(f"모델을 받지 못했어요: {msg['error']}")
            if msg.get("digest") and msg.get("total"):
                layers[msg["digest"]] = (int(msg.get("completed") or 0), int(msg["total"]))
                on_bytes(sum(c for c, _ in layers.values()), sum(t for _, t in layers.values()))
            if msg.get("status") == "success":
                return
    raise OllamaError("모델 받기가 끝나기 전에 연결이 끊겼어요.")
