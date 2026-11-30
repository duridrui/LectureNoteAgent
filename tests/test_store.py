import os
import unicodedata

import pytest
from fakes import fake_filesystem_server

from lecture_note_agent.mcp_files import McpFiles
from lecture_note_agent.store import LocalFolderStore, McpFolderStore, StoreError, refuse_all


@pytest.fixture(params=["local", "mcp"])
def make_store(request):
    """저장소 만드는 함수 — 아래 규칙 시험을 직접 판과 MCP 판(가짜 서버) 둘 다로 돌린다."""
    opened = []

    def make(root, confirm_overwrite=refuse_all):
        if request.param == "local":
            store = LocalFolderStore(root, confirm_overwrite)
        else:
            store = McpFolderStore(root, McpFiles(fake_filesystem_server([])), confirm_overwrite)
        opened.append(store)
        return store

    yield make
    for store in opened:
        store.close()


@pytest.fixture
def store(make_store, tmp_path):
    return make_store(tmp_path / "강의")


def test_write_read_list(store):
    assert store.write_text("노트_Claude.md", "# 노트\n") is True
    assert store.write_text("작업/구간_01.md", "a") is True  # 하위 폴더는 알아서 만든다
    assert store.read_text("노트_Claude.md") == "# 노트\n"
    names = [(e.name, e.is_dir) for e in store.list_dir()]
    assert names == [("작업", True), ("노트_Claude.md", False)]
    assert store.exists("작업/구간_01.md") and not store.exists("없음.md")


@pytest.mark.parametrize("bad", ["../밖.md", "a/../../밖.md", "/etc/passwd", "C:\\Windows\\x.txt", "..\\밖.md", "D:x.md",
                                 ".vscode/settings.json", "작업/.git/config.txt", ".숨김.md", "노트.md:숨은.txt",
                                 "노트\n[FILE] 가짜.md", "노트\u2028.md", "작업\r/노트.md"])
def test_rejects_paths_outside(store, bad):
    with pytest.raises(StoreError):
        store.write_text(bad, "x")
    with pytest.raises(StoreError):
        store.read_text(bad)
    assert store.exists(bad) is False


def test_rejects_symlink_escape(store, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("키", encoding="utf-8")
    try:
        os.symlink(outside, store.root / "link")
    except OSError:
        pytest.skip("심볼릭 링크를 만들 수 없는 환경")
    with pytest.raises(StoreError):
        store.read_text("link/secret.txt")


@pytest.mark.parametrize("name", ["a.py", "a.exe", "noext", "."])
def test_only_text_files_writable(store, name):
    with pytest.raises(StoreError):
        store.write_text(name, "x")


def test_overwrite_needs_confirmation(make_store, tmp_path):
    asked = []
    (tmp_path / "노트.md").write_text("처음", encoding="utf-8")  # 앞선 실행이 남긴 파일
    s = make_store(tmp_path, lambda p: asked.append(p) or False)
    assert s.write_text("노트.md", "다시") is False  # 거절 → 그대로
    assert s.read_text("노트.md") == "처음" and asked == ["노트.md"]

    s2 = make_store(tmp_path, lambda p: True)
    assert s2.write_text("노트.md", "다시") is True
    assert s2.read_text("노트.md") == "다시"


def test_group_write_asks_once_and_not_again_for_own_files(make_store, tmp_path):
    """노트 md·html 은 한 번만 묻고, 거절하면 둘 다 쓰지 않는다. 이번에 이 저장소로 쓴 파일은 다시 묻지 않는다."""
    asked = []
    (tmp_path / "노트.md").write_text("옛 md", encoding="utf-8")
    (tmp_path / "노트.html").write_text("옛 html", encoding="utf-8")
    no = make_store(tmp_path, lambda p: asked.append(p) or False)
    assert no.write_texts({"노트.md": "새 md", "노트.html": "새 html"}) is False
    assert asked == ["노트.md"] and no.read_text("노트.html") == "옛 html"
    yes = make_store(tmp_path, lambda p: asked.append(p) or True)
    assert yes.write_texts({"노트.md": "새 md", "노트.html": "새 html"}) is True
    assert yes.write_text("노트.html", "문제까지 넣은 html") is True
    assert asked == ["노트.md", "노트.md"] and yes.read_text("노트.html") == "문제까지 넣은 html"
    with pytest.raises(StoreError):  # 하나라도 못 쓰는 이름이면 아무것도 쓰지 않는다
        yes.write_texts({"노트.md": "또", "노트.exe": "x"})
    assert yes.read_text("노트.md") == "새 md"


def test_hidden_temp_files_not_listed(store):
    (store.root / ".lna-x.tmp").write_text("", encoding="utf-8")
    assert store.list_dir() == []


def test_rejects_symlink_to_hidden_inside(store):
    (store.root / ".git").mkdir()
    try:
        os.symlink(store.root / ".git", store.root / "작업")
    except OSError:
        pytest.skip("심볼릭 링크를 만들 수 없는 환경")
    with pytest.raises(StoreError):
        store.write_text("작업/config.txt", "x")


def test_same_file_under_another_spelling_still_asks(make_store, tmp_path):
    """대소문자·한글 자모 조합 방식만 다른 이름은 같은 파일일 수 있다 — 덮어쓰기 질문을 건너뛰지 않는다."""
    asked = []
    (tmp_path / "노트_Claude.md").write_text("처음", encoding="utf-8")
    s = make_store(tmp_path, lambda p: asked.append(p) or False)
    case_sensitive = not (tmp_path / "노트_claude.md").exists()
    for name in ("노트_Claude.md", unicodedata.normalize("NFD", "노트_Claude.md")):
        assert s.write_text(name, "다시") is False
    if not case_sensitive or isinstance(s, McpFolderStore):  # MCP 판은 파일 시스템을 몰라 늘 같은 파일로 본다
        assert s.write_text("노트_claude.md", "다시") is False
    assert (tmp_path / "노트_Claude.md").read_text(encoding="utf-8") == "처음"
