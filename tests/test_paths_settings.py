import json

from lecture_note_agent.paths import safe_folder_name
from lecture_note_agent.settings import Settings, load_settings, mask_secret, save_settings


def test_safe_folder_name_windows_rules():
    assert safe_folder_name("강의 01") == "강의 01"
    assert safe_folder_name('a<b>c:"d/e\\f|g?h*') == "a_b_c__d_e_f_g_h_"
    assert safe_folder_name("  끝 마침표...  ") == "끝 마침표"
    assert safe_folder_name("CON") == "CON_"
    assert safe_folder_name("   ") == "강의"
    assert len(safe_folder_name("가" * 200)) <= 80


def test_settings_roundtrip(tmp_path):
    p = tmp_path / "settings.json"
    s = Settings(model="groq", groq_api_key="gsk_abcdefghijk")
    save_settings(s, p)
    assert load_settings(p) == s


def test_settings_missing_file_gives_defaults(tmp_path):
    assert load_settings(tmp_path / "없음.json") == Settings()


def test_settings_broken_file_is_kept_aside(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{깨짐", encoding="utf-8")
    assert load_settings(p) == Settings()
    assert (tmp_path / "settings.json.broken").exists()


def test_settings_ignores_unknown_and_bad_values(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"model": "gpt", "옛키": "x", "stt": 3}), encoding="utf-8")
    s = load_settings(p)
    assert s.model == "claude" and s.stt == "local"


def test_redacted_hides_keys():
    s = Settings(claude_api_key="sk-ant-1234567890")
    assert "1234567890" not in json.dumps(s.redacted())
    assert mask_secret("") == ""


def test_env_keys_fill_only_empty():
    from lecture_note_agent.settings import with_env_keys
    env = {"ANTHROPIC_API_KEY": " sk-env ", "GROQ_API_KEY": ""}
    s = with_env_keys(Settings(), env)
    assert s.claude_api_key == "sk-env" and s.groq_api_key == ""
    assert with_env_keys(Settings(claude_api_key="sk-file"), env).claude_api_key == "sk-file"


def test_busy_settings_file_is_not_treated_as_broken(tmp_path, monkeypatch):
    """Windows 에서 다른 쪽이 바꿔치기하는 순간 읽으면 '사용 중'으로 거절된다. 그것을 깨진 파일로 보고
    옆으로 치우면 다음 저장이 기본값(키 없음)으로 덮어 API 키가 사라진다 — 다시 해 보고, 그래도 안 되면 오류를 낸다."""
    import pathlib

    import pytest
    path = tmp_path / "settings.json"
    save_settings(Settings(claude_api_key="sk-ant-keep"), path)
    real = pathlib.Path.read_text
    busy = {"n": 3}

    def flaky(self, *a, **k):
        if self == path and busy["n"] > 0:
            busy["n"] -= 1
            raise PermissionError(13, "사용 중")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", flaky)
    assert load_settings(path).claude_api_key == "sk-ant-keep"
    busy["n"] = 100
    with pytest.raises(PermissionError):
        load_settings(path)
    assert not (tmp_path / "settings.json.broken").exists() and path.is_file()


def test_concurrent_updates_keep_every_field(tmp_path):
    import threading

    from lecture_note_agent.settings import update_settings
    path = tmp_path / "settings.json"
    save_settings(Settings(claude_api_key="sk-ant-keep"), path)
    threads = [threading.Thread(target=update_settings, args=(path,), kwargs={"stt": s})
               for s in ("gpu", "cpu", "groq") * 10]
    threads += [threading.Thread(target=update_settings, args=(path,), kwargs={"save_root": f"/x/{i}"}) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    s = load_settings(path)
    assert s.claude_api_key == "sk-ant-keep" and s.save_root.startswith("/x/")
