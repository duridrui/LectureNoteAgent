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
