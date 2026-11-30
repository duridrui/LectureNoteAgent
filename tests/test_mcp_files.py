"""filesystem MCP 다리와 MCP 판 저장소 — 가짜 서버로 규칙을, 진짜 서버가 있으면 실제 연결까지 본다."""

import os
from pathlib import Path

import pytest
from fakes import fake_filesystem_server
from mcp.client.stdio import StdioServerParameters

from lecture_note_agent import mcp_files
from lecture_note_agent.mcp_files import ALLOWED_TOOLS, McpError, McpFiles, McpToolError, server_command
from lecture_note_agent.store import McpFolderStore, StoreError, open_mcp_store


@pytest.fixture
def log():
    return []


@pytest.fixture
def files(log):
    with McpFiles(fake_filesystem_server(log)) as f:
        yield f


def test_only_four_tools_reach_the_server(files, log, tmp_path):
    (tmp_path / "가.md").write_text("x", encoding="utf-8")
    with pytest.raises(McpError, match="허용하지 않은"):
        files.call("move_file", source=str(tmp_path / "가.md"), destination=str(tmp_path / "나.md"))
    assert log == [] and (tmp_path / "가.md").exists()  # 서버에 보내지도 않았다
    assert files.call("list_directory", path=str(tmp_path)) == "[FILE] 가.md"
    assert set(ALLOWED_TOOLS) == {"list_directory", "read_text_file", "write_file", "create_directory"}


def test_store_uses_mcp_for_every_file_access(files, log, tmp_path):
    store = McpFolderStore(tmp_path, files, lambda _: True)
    assert store.write_text("작업/구간_01.md", "가\n나") is True
    assert store.read_text("작업/구간_01.md") == "가\n나"
    assert [(e.name, e.is_dir) for e in store.list_dir()] == [("작업", True)]
    assert store.list_dir("작업")[0].size is None  # 서버 목록에는 크기가 없다 — 0 으로 꾸미지 않는다
    assert {"create_directory", "write_file", "read_text_file", "list_directory"} <= set(log)
    assert "move_file" not in log


def test_server_error_reaches_caller_without_the_full_path(files, tmp_path):
    with pytest.raises(McpToolError):
        files.call("read_text_file", path=str(tmp_path / "없음.md"))
    store = McpFolderStore(tmp_path, files)
    (tmp_path / "깨짐.md").write_bytes(b"\xff\xfe")  # 서버가 읽다 실패하는 파일
    with pytest.raises(StoreError) as e:
        store.read_text("깨짐.md")
    assert str(tmp_path.resolve()) not in str(e.value)  # 사용자 폴더 전체 경로는 지운다


def test_failed_listing_stops_the_write_instead_of_overwriting(log, tmp_path):
    """목록을 못 읽으면 '파일이 없다'가 아니라 '모른다'다 — 묻지 않고 덮어쓰지 않도록 쓰기를 멈춘다."""
    (tmp_path / "노트.md").write_text("처음", encoding="utf-8")
    asked = []
    for broken in ({"error": "EACCES: permission denied, scandir '/x/ENOENT: y'"}, {"reply": "[FILE] 가.md\n알 수 없는 줄"},
                   {"reply": "[LINK] 노트.md"}):
        with McpFiles(fake_filesystem_server(log, listing=broken)) as files:
            store = McpFolderStore(tmp_path, files, lambda p: asked.append(p) or True)
            with pytest.raises(StoreError):
                store.write_text("노트.md", "덮어씀")
            assert store.exists("노트.md") is False  # exists 는 예외 대신 False — 쓰기 길은 위처럼 멈춘다
    assert (tmp_path / "노트.md").read_text(encoding="utf-8") == "처음" and asked == [] and "write_file" not in log


def test_missing_parent_folder_means_new_file(files, tmp_path):
    store = McpFolderStore(tmp_path, files)  # 덮어쓰기는 늘 거절 — 새 파일이라 묻지 않고 쓴다
    assert store.exists("없는폴더/노트.md") is False
    assert store.write_text("없는폴더/노트.md", "새 글") is True
    (tmp_path / "파일.md").write_text("x", encoding="utf-8")
    with pytest.raises(StoreError):  # 파일 아래에는 쓸 수 없다 — 서버가 거절한 이유가 그대로 온다
        store.write_text("파일.md/노트.md", "x")


def test_start_fails_clearly_when_server_lacks_a_tool(log):
    with pytest.raises(McpError, match="write_file"):
        McpFiles(fake_filesystem_server(log, without=("write_file",)))


def test_start_fails_clearly_when_command_is_missing():
    with pytest.raises(McpError, match="시작하지 못했습니다"):
        McpFiles(StdioServerParameters(command="lna-no-such-command-for-test", args=[]), start_timeout=20)


def test_call_after_close_is_an_error_not_a_hang(log, tmp_path):
    files = McpFiles(fake_filesystem_server(log))
    files.close()
    files.close()  # 두 번 닫아도 된다
    with pytest.raises(McpError, match="닫았습니다"):
        files.call("list_directory", path=str(tmp_path))


def _portable_node(tmp_path: Path, *, node: bool = True, server: bool = True) -> Path:
    d = tmp_path / "node"
    if server:
        js = d / "node_modules" / "@modelcontextprotocol" / "server-filesystem" / "dist" / "index.js"
        js.parent.mkdir(parents=True)
        js.write_text("", encoding="utf-8")
    if node:
        d.mkdir(exist_ok=True)
        (d / "node.exe").write_text("", encoding="utf-8")
    return d


def test_server_command_prefers_portable_node(tmp_path):
    d = _portable_node(tmp_path)
    cmd = server_command(tmp_path / "강의", node_dir=d, which=lambda _: None)
    assert cmd == [str(d / "node.exe"), str(d / "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js"),
                   str(tmp_path / "강의")]
    # 폴더에 Node 가 없으면 PATH 의 node 로 그 서버를 띄운다
    d2 = _portable_node(tmp_path / "b", node=False)
    assert server_command(tmp_path, node_dir=d2, which=lambda n: f"/usr/bin/{n}")[0] == "/usr/bin/node"


def test_server_command_says_what_is_missing(tmp_path, monkeypatch):
    with pytest.raises(McpError, match="MCP 서버\\)가 없습니다"):
        server_command(tmp_path, node_dir=_portable_node(tmp_path, server=False), which=lambda _: None)
    with pytest.raises(McpError, match="Node.js 를 찾지 못했습니다"):
        server_command(tmp_path, node_dir=_portable_node(tmp_path / "b", node=False), which=lambda _: None)
    monkeypatch.delenv(mcp_files.NODE_DIR_ENV, raising=False)
    with pytest.raises(McpError, match="Node.js 가 없습니다"):
        server_command(tmp_path, which=lambda _: None)
    npx = server_command(tmp_path, which=lambda n: f"/usr/bin/{n}")
    assert npx[:2] == ["npx", "-y"] and npx[2].endswith(f"@{mcp_files.SERVER_VERSION}") and npx[3] == str(tmp_path)


def test_node_dir_from_environment():
    assert mcp_files.bundled_node_dir({}) is None
    assert mcp_files.bundled_node_dir({mcp_files.NODE_DIR_ENV: " /opt/node "}) == Path("/opt/node")


# ── 진짜 서버 — 휴대용 Node 폴더를 LNA_NODE_DIR 로 알려 줬을 때만 ──────────
real_server = pytest.mark.skipif(not os.environ.get(mcp_files.NODE_DIR_ENV),
                                 reason=f"{mcp_files.NODE_DIR_ENV} 에 서버가 든 Node 폴더를 주면 돈다")


@real_server
def test_real_server_round_trip_and_folder_limit(tmp_path):
    outside = tmp_path / "밖.md"
    outside.write_text("밖", encoding="utf-8")
    asked = []
    store = open_mcp_store(tmp_path / "강의 폴더", lambda p: asked.append(p) or True)
    try:
        assert store.write_texts({"노트_claude.md": "# 노트\n", "작업/구간_01.md": "가"}) is True
        assert store.read_text("노트_claude.md") == "# 노트\n"
        assert [(e.name, e.is_dir) for e in store.list_dir()] == [("작업", True), ("노트_claude.md", False)]
        assert store.exists("작업/구간_01.md") and not store.exists("없음.md")
        assert store.write_text("노트_claude.md", "둘째") is True and asked == []  # 이번에 쓴 파일은 묻지 않는다
        # 앱의 경로 검사를 건너뛰고 서버에 바로 물어도, 허용 폴더 밖은 서버가 거부한다(두 겹).
        with pytest.raises(McpToolError, match="(?i)denied|outside"):
            store._files.call("read_text_file", path=str(outside))
        with pytest.raises(McpToolError):
            store._files.call("write_file", path=str(outside), content="덮어씀")
    finally:
        store.close()
    assert outside.read_text(encoding="utf-8") == "밖"
    again = open_mcp_store(tmp_path / "강의 폴더", lambda p: asked.append(p) or False)
    try:
        assert again.write_text("노트_claude.md", "셋째") is False and asked == ["노트_claude.md"]
        assert again.read_text("노트_claude.md") == "둘째"
    finally:
        again.close()


def test_bundled_server_version_is_pinned_in_the_lock_file():
    """설치 파일에 넣는 서버 판(잠금 파일)과 앱이 기대하는 판이 같아야 한다."""
    import json

    lock = json.loads((Path(__file__).parent.parent / "installer/mcp-server/package-lock.json").read_text(encoding="utf-8"))
    server = lock["packages"][f"node_modules/{mcp_files.SERVER_PACKAGE}"]
    assert server["version"] == mcp_files.SERVER_VERSION and server["integrity"].startswith("sha512-")
    assert all("integrity" in p for name, p in lock["packages"].items() if name)
