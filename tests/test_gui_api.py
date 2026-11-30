"""화면 다리(gui_api.Api) 시험 — 창·네트워크 없이 가짜 함수만 끼워 돌린다."""

import json

import pytest

from lecture_note_agent.gui_api import Api
from lecture_note_agent.settings import load_settings

CLAUDE_KEY = "sk-ant-api03-SECRETSECRET"


@pytest.fixture
def env(tmp_path):
    audio = tmp_path / "녹음.m4a"
    audio.write_bytes(b"\0" * 10)
    picks = {}
    api = Api(settings_file=tmp_path / "cfg" / "settings.json", root=tmp_path / "강의들",
              pick=lambda kind: picks.get(kind), environ={}, probe_ollama=lambda url: True,
              has_local_whisper=lambda: True, audio_duration=lambda p: 3725.0)
    return api, tmp_path, audio, picks


def params(**kw):
    base = {"title": "강의 03", "audio": "", "pdf": "", "stt": "local", "model": "ollama"}
    return {**base, **kw}


def test_save_key_writes_same_settings_file_and_never_returns_key(env):
    api, tmp_path, *_ = env
    assert api.state()["keys"]["claude"]["set"] is False
    r = api.save_key("claude", f"  {CLAUDE_KEY}\n")
    assert r["ok"] and r["keys"]["claude"]["set"] and not r["keys"]["claude"]["from_env"]
    # 명령줄 set-key 와 같은 파일·같은 칸
    assert load_settings(tmp_path / "cfg" / "settings.json").claude_api_key == CLAUDE_KEY
    # 화면으로 가는 어떤 답에도 키 원문이 없다
    for out in (r, api.state()):
        assert "SECRETSECRET" not in json.dumps(out, ensure_ascii=False)
    assert api.save_key("claude", "  ")["ok"] is False
    assert api.save_key("claude", "sk ant 12345")["ok"] is False
    assert api.save_key("ollama", "abcdefghij")["ok"] is False


def test_env_key_shown_as_set_but_not_written(tmp_path):
    api = Api(settings_file=tmp_path / "s.json", root=tmp_path, environ={"GROQ_API_KEY": "gsk_fromenv123456"})
    k = api.state()["keys"]["groq"]
    assert k["set"] and k["from_env"] and "fromenv123456" not in json.dumps(k)
    assert not (tmp_path / "s.json").exists()


def test_check_needs_title_audio_or_transcript_model_and_keys(env):
    api, tmp_path, audio, _ = env
    r = api.check(params(title="", model=""))
    assert not r["ok"] and any("강의 이름" in p for p in r["problems"]) and any("모델" in p for p in r["problems"])
    r = api.check(params())  # 녹음도 전사.txt 도 없음
    assert not r["ok"] and "녹음 파일" in r["problems"][0]
    assert api.check(params(audio=str(audio)))["ok"]
    r = api.check(params(audio=str(audio), model="claude"))
    assert not r["ok"] and "Claude Haiku 5.5 API 키" in r["problems"][0]
    r = api.check(params(audio=str(audio), stt="groq"))
    assert not r["ok"] and "Groq API 키" in r["problems"][0]
    # 강의 폴더에 전사.txt 가 있으면 녹음 없이도 되고, 받아쓰기 방식은 따지지 않는다
    folder = tmp_path / "강의들" / "강의 03"
    folder.mkdir(parents=True)
    (folder / "전사.txt").write_text("[00:00] 안녕", encoding="utf-8")
    (folder / "노트_ollama.md").write_text("# 노트", encoding="utf-8")  # 파일 이름의 모델 이름은 소문자
    r = api.check(params(stt="groq"))
    assert r["ok"] and r["has_transcript"] and r["existing"] == ["ollama"] and r["has_note"]
    assert r["folder"] == str(folder) and not api.check(params(model="groq"))["has_note"]


def test_check_local_whisper_missing(env):
    api, tmp_path, audio, _ = env
    api._has_local_whisper = lambda: False
    r = api.check(params(audio=str(audio)))
    assert not r["ok"] and "faster-whisper" in r["problems"][0]


def test_pick_file_reports_audio_and_rejects_wrong_kind(env):
    api, tmp_path, audio, picks = env
    assert api.pick_file("audio") == {"ok": False, "cancelled": True}
    picks["audio"] = str(audio)
    r = api.pick_file("audio")
    assert r["ok"] and r["name"] == "녹음.m4a" and r["info"].startswith("1시간 2분")
    bad = tmp_path / "메모.txt"
    bad.write_text("x", encoding="utf-8")
    picks["audio"] = str(bad)
    assert api.pick_file("audio")["ok"] is False
    picks["pdf"] = str(bad)
    assert "PDF" in api.pick_file("pdf")["error"]
    assert api.pick_file("exe")["ok"] is False


def test_pick_pdf_counts_pages(env):
    pdfium = pytest.importorskip("pypdfium2")
    api, tmp_path, _, picks = env
    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 150)
    doc.new_page(200, 150)
    path = tmp_path / "강의.pdf"
    doc.save(str(path))
    picks["pdf"] = str(path)
    r = api.pick_file("pdf")
    assert r["ok"] and r["pages"] == 2 and "스캔본" in r["warn"]
