"""넣기·설정 화면의 파이썬 쪽 — 저장 위치, 끌어다 놓기, 받아쓰기 고르기, GPU 가속 칸, 로컬 모델(Ollama) 칸."""

import io
import json
from pathlib import Path

import pytest

from lecture_note_agent import gpu, ollama
from lecture_note_agent.gui_api import Api
from lecture_note_agent.settings import load_settings


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    audio = tmp_path / "in" / "강의_01.m4a"
    audio.parent.mkdir()
    audio.write_bytes(b"\0" * 10)
    picked = {}
    gpu_state = {"probe": ("NVIDIA GeForce RTX 4090", ""), "ready": True}
    api = Api(settings_file=tmp_path / "cfg" / "settings.json", root=tmp_path / "문서" / "LectureNoteAgent",
              pick_dir=lambda current: picked.get("dir"), environ={}, probe_ollama=lambda url: True,
              has_local_whisper=lambda: True, audio_duration=lambda p: 7200.0, files_problem=lambda: "",
              ollama_exe=lambda: Path("ollama"), ollama_has_model=lambda url, model, running: True,
              gpu_probe=lambda: gpu_state["probe"], gpu_ready=lambda: gpu_state["ready"])
    monkeypatch.setattr(gpu, "installed_size", lambda folder=None: int(1.7 * 2**30))
    return api, tmp_path, audio, picked, gpu_state


def params(**kw):
    return {"title": "강의_01", "audio": "", "pdf": "", "stt": "gpu", "model": "claude", **kw}


def test_save_location_default_change_and_reset(api_env):
    api, tmp_path, audio, picked, _ = api_env
    save = api.state()["save"]
    assert save["is_default"] and save["writable"] and save["path"].endswith("LectureNoteAgent")
    other = tmp_path / "D" / "강의노트"
    other.mkdir(parents=True)
    picked["dir"] = str(other)
    r = api.pick_folder()
    assert r["ok"] and r["save"]["path"] == str(other) and not r["save"]["is_default"]
    assert load_settings(tmp_path / "cfg" / "settings.json").save_root == str(other)  # 다음 실행에도 기억
    api.save_key("claude", "sk-ant-api03-0123456789")
    chk = api.check(params(audio=str(audio)))
    assert chk["ok"] and chk["folder"] == str(other / "강의_01") and chk["target"]["name"] == "강의_01"
    picked.pop("dir")
    assert api.pick_folder()["cancelled"] and api.state()["save"]["path"] == str(other)
    r = api.reset_folder()
    assert r["save"]["is_default"] and load_settings(tmp_path / "cfg" / "settings.json").save_root == ""


def test_same_name_folder_gets_a_number_and_is_never_overwritten(api_env):
    api, tmp_path, audio, _, _ = api_env
    api.save_key("claude", "sk-ant-api03-0123456789")
    root = tmp_path / "문서" / "LectureNoteAgent"
    (root / "강의_01").mkdir(parents=True)
    chk = api.check(params(audio=str(audio)))
    assert chk["target"]["renamed"] and chk["target"]["name"] == "강의_01 (2)"
    (root / "강의_01 (2)").mkdir()
    assert api.check(params(audio=str(audio)))["target"]["name"] == "강의_01 (3)"
    # 녹음 없이 이름만 — 그 폴더의 전사.txt 로 다시 만드는 경우는 같은 폴더
    (root / "강의_01" / "전사.txt").write_text("[00:00] 안녕", encoding="utf-8")
    chk = api.check(params())
    assert chk["ok"] and chk["target"]["name"] == "강의_01" and not chk["target"]["renamed"]


def test_unwritable_location_blocks_start_with_reason(api_env):
    api, tmp_path, audio, picked, _ = api_env
    api.save_key("claude", "sk-ant-api03-0123456789")
    missing = tmp_path / "없는 폴더"
    picked["dir"] = str(missing)
    assert api.pick_folder()["save"]["writable"] is False
    chk = api.check(params(audio=str(audio)))
    assert not chk["ok"] and chk["reason"]["text"] == "저장 위치를 고치면 만들 수 있어요"
    assert chk["target"]["error"].startswith("이 위치에는 쓸 수 없어요")


def test_reason_and_summary_line(api_env):
    api, tmp_path, audio, _, gpu_state = api_env
    chk = api.check(params(title="", audio=""))
    assert chk["reason"] == {"text": "녹음 파일을 넣으면 만들 수 있어요", "link": None} and chk["target"] is None
    chk = api.check(params(audio=str(audio)))
    assert chk["reason"]["link"] == "key-claude"
    api.save_key("claude", "sk-ant-api03-0123456789")
    chk = api.check(params(audio=str(audio)))
    # 2시간 녹음: GPU 받아쓰기 약 2분 + 노트 4분
    assert chk["ok"] and chk["summary"].startswith("고른 모델 1개 · 받아쓰기 GPU · 예상 ")
    assert api.check(params(audio=str(audio), stt="cpu"))["summary"].startswith("고른 모델 1개 · 받아쓰기 CPU")
    # Ollama 모델이 없으면 카드는 골라지고 [노트 만들기]만 막힌다
    api._ollama_has_model = lambda url, model, running: False
    chk = api.check(params(audio=str(audio), model="ollama"))
    assert not chk["ok"] and chk["ollama"] == {"ready": False, "has_model": False}
    assert chk["reason"] == {"text": "Ollama 모델을 받으면 만들 수 있어요 · 설정에서 받기", "link": "ollama"}
    # GPU 를 골랐는데 라이브러리가 없으면 시작하지 않는다
    gpu_state["ready"] = False
    assert not api.check(params(audio=str(audio)))["ok"]


def test_stt_choice_default_and_kept(api_env):
    api, tmp_path, _, _, gpu_state = api_env
    assert api.state()["stt"] == "gpu"  # 처음: GPU 를 쓸 수 있으면 GPU
    gpu_state["ready"] = False
    assert api.state()["stt"] == "cpu"  # 라이브러리가 없으면 CPU
    gpu_state["ready"] = True
    assert api.set_stt("cpu")["ok"] and api.state()["stt"] == "cpu"  # 고른 값은 그대로
    assert api.set_stt("groq")["ok"] and api.state()["stt"] == "groq"
    assert api.set_stt("엉뚱함")["ok"] is False


def test_drop_files_sorts_kinds_and_reports_the_rest(api_env, tmp_path):
    api, tmp_path, audio, _, _ = api_env
    audio2 = audio.with_name("강의_02.m4a")
    audio2.write_bytes(b"\0" * 10)
    doc = audio.with_name("강의_메모.docx")
    doc.write_text("x", encoding="utf-8")
    out = api.drop_files([str(audio), str(audio2), str(doc)])
    assert out["audio"]["name"] == "강의_01.m4a" and out["pdf"] is None
    kinds = [(n["kind"], n["title"]) for n in out["notices"]]
    assert ("error", "강의_메모.docx 는 넣을 수 없어요") in kinds
    assert ("info", "녹음 파일은 하나만 넣어요 — 강의_01.m4a 만 넣었어요") in kinds
    assert api.drop_files([]) == {"audio": None, "pdf": None, "notices": []}


def test_gpu_status_states(api_env):
    api, _, _, _, gpu_state = api_env
    assert api.gpu_status()["state"] == "ready" and api.gpu_status()["size_text"] == "1.7 GB"
    gpu_state["ready"] = False
    st = api.gpu_status()
    assert st["state"] == "missing" and st["size_text"] == "약 1.1 GB" and st["name"] == "NVIDIA GeForce RTX 4090"
    api._gpu_fetch.update(state="downloading", got=gpu.DOWNLOAD_SIZE // 2, t0=api._clock() - 10)
    st = api.gpu_status()
    assert st["state"] == "downloading" and st["pct"] == 50 and st["eta_s"] is not None
    api._gpu_fetch.update(state="failed", error="연결 끊김")
    assert api.gpu_status()["error"] == "연결 끊김"
    gpu_state["probe"] = ("", "NVIDIA GPU 를 찾지 못함")
    assert api.gpu_status()["state"] in ("none", "unsupported")


def test_ollama_status_three_lines(api_env):
    api, *_ = api_env
    st = api.ollama_status()
    assert st["installed"] and st["running"] and st["has_model"] and st["ready"]
    assert st["model"] == "qwen3:8b" and st["model_size_text"] == "약 5.2 GB" and st["pull"]["state"] == "idle"
    api._ollama_exe = lambda: None
    api._probe = lambda url: False
    api._ollama_has_model = lambda url, model, running: False
    st = api.ollama_status()
    assert not st["installed"] and not st["running"] and not st["ready"]
    assert api.save_ollama_url("ftp://x")["ok"] is False
    r = api.save_ollama_url("http://localhost:11435")
    assert r["ok"] and r["status"]["url"] == "http://localhost:11435" and not r["status"]["is_default_url"]
    assert api.save_ollama_url("")["status"]["is_default_url"]


def test_ollama_pull_adds_layers_and_stops(monkeypatch):
    lines = [{"status": "pulling manifest"},
             {"status": "pulling a", "digest": "a", "total": 100, "completed": 40},
             {"status": "pulling b", "digest": "b", "total": 300, "completed": 0},
             {"status": "pulling a", "digest": "a", "total": 100, "completed": 100},
             {"status": "success"}]
    body = io.BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in lines))
    seen = []
    ollama.pull("http://localhost:11434", "qwen3:8b", lambda got, total: seen.append((got, total)), lambda: False,
                opener=lambda req, timeout: body)
    assert seen == [(40, 100), (40, 400), (100, 400)]
    with pytest.raises(ollama.Cancelled):
        ollama.pull("http://x", "m", lambda g, t: None, lambda: True, opener=lambda req, timeout: io.BytesIO(b"{}\n"))
    err = io.BytesIO(b'{"error": "pull model manifest: file does not exist"}\n')
    with pytest.raises(ollama.OllamaError, match="file does not exist"):
        ollama.pull("http://x", "m", lambda g, t: None, lambda: False, opener=lambda req, timeout: err)


def test_ollama_start_only_local_and_passes_context_length():
    calls = []
    with pytest.raises(ollama.OllamaError, match="다른 PC"):
        ollama.start("http://192.168.0.9:11434", Path("ollama"), {}, popen=lambda *a, **k: calls.append(a))
    with pytest.raises(ollama.OllamaError, match="깔려 있지"):
        ollama.start("http://localhost:11434", None, {})
    with pytest.raises(ollama.OllamaError, match="켜지지 않았어요"):
        ollama.start("http://localhost:11435", Path("ollama"), {}, wait_sec=0.1,
                     popen=lambda args, **k: calls.append((args, k["env"])))
    args, env = calls[-1]
    assert args == ["ollama", "serve"] and env["OLLAMA_CONTEXT_LENGTH"] == "32768"
    assert env["OLLAMA_HOST"] == "127.0.0.1:11435"


def test_localhost_goes_to_ipv4():
    assert ollama.http_base("http://localhost:11434/") == "http://127.0.0.1:11434"
    assert ollama.http_base("http://localhost") == "http://127.0.0.1"
    assert ollama.http_base("http://192.168.0.9:11434") == "http://192.168.0.9:11434"


def test_has_model_reads_manifest_when_off(tmp_path):
    env = {"OLLAMA_MODELS": str(tmp_path)}
    assert not ollama.has_model("http://x", "qwen3:8b", False, env)
    m = tmp_path / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "8b"
    m.parent.mkdir(parents=True)
    m.write_text("{}", encoding="utf-8")
    assert ollama.has_model("http://x", "qwen3:8b", False, env)
