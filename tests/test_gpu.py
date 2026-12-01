"""GPU 라이브러리 준비 — 받기·확인·풀기와, 못 했을 때 CPU 로 내려가는지 (src/lecture_note_agent/gpu.py)."""

import hashlib
import io
import os
import re
import sys
import time
import types
import zipfile
from types import SimpleNamespace as NS

import pytest

from lecture_note_agent import gpu, paths, stt


def make_zip(root: str, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{root}/LICENSE", b"license text")
        for name, data in files.items():
            z.writestr(f"{root}/bin/{name}", data)
        z.writestr(f"{root}/lib/x64/skip.lib", b"not needed")
    return buf.getvalue()


@pytest.fixture
def fake_redist(tmp_path, monkeypatch):
    """작은 가짜 zip 두 개를 배포처 대신 내준다. 받은 횟수는 calls 에 남는다."""
    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path / "cache")
    blobs = {
        "https://example.invalid/a.zip": make_zip("a-archive", {"liba.dll": b"A" * 3000, "extra.dll": b"x"}),
        "https://example.invalid/b.zip": make_zip("b-archive", {"libb.dll": b"B" * 5000}),
    }
    packages = (
        gpu.Package("A 1.0", "https://example.invalid/a.zip", len(blobs["https://example.invalid/a.zip"]),
                    hashlib.sha256(blobs["https://example.invalid/a.zip"]).hexdigest(), ("liba.dll",)),
        gpu.Package("B 2.0", "https://example.invalid/b.zip", len(blobs["https://example.invalid/b.zip"]),
                    hashlib.sha256(blobs["https://example.invalid/b.zip"]).hexdigest(), ("libb.dll",)),
    )
    monkeypatch.setattr(gpu, "PACKAGES", packages)
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return io.BytesIO(blobs[url])

    return NS(opener=opener, calls=calls, blobs=blobs, packages=packages, root=tmp_path / "cache")


def test_libs_are_downloaded_checked_and_kept(fake_redist):
    status = []
    folder = gpu.ensure_libs(status.append, lambda: False, fake_redist.opener)
    assert folder == gpu.libs_dir()
    assert (folder / "liba.dll").read_bytes() == b"A" * 3000 and (folder / "libb.dll").read_bytes() == b"B" * 5000
    assert not (folder / "extra.dll").exists() and not list(folder.glob("*.zip"))  # 정한 DLL 만, zip 은 지운다
    assert (folder / "LICENSE-A.txt").is_file() and (folder / "ready.txt").is_file()
    assert any("내려받는 중" in s for s in status) and any("푸는 중" in s for s in status)
    assert not list(folder.parent.glob("*.part-*"))
    # 두 번째부터는 받지 않는다
    assert gpu.ensure_libs(status.append, lambda: False, fake_redist.opener) == folder
    assert len(fake_redist.calls) == 2


def test_wrong_hash_leaves_nothing_behind(fake_redist, monkeypatch):
    bad = fake_redist.packages[1]
    monkeypatch.setattr(gpu, "PACKAGES", (fake_redist.packages[0], gpu.Package(bad.name, bad.url, bad.size, "0" * 64,
                                                                                 bad.dlls)))
    with pytest.raises(gpu.GpuLibError, match="SHA256"):
        gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener)
    cuda = gpu.libs_dir().parent
    assert not gpu.libs_dir().exists() and not list(cuda.glob("*.part-*"))


def test_short_download_is_rejected(fake_redist, monkeypatch):
    url = fake_redist.packages[0].url
    data = fake_redist.blobs[url]
    with pytest.raises(gpu.GpuLibError, match="끝까지 받지 못함"):
        gpu.ensure_libs(lambda s: None, lambda: False, lambda u, timeout: io.BytesIO(data[:-10]))
    assert not gpu.libs_dir().exists()


def test_cancel_while_downloading(fake_redist, monkeypatch):
    """받는 도중(첫 조각을 받은 뒤) 중지 — 풀기 전에 멈추고 받던 것은 남기지 않는다."""
    monkeypatch.setattr(gpu, "_MB", 1000)  # 가짜 zip 이 여러 조각으로 오게
    asked = []
    reads = []

    def opener(url, timeout):
        body = io.BytesIO(fake_redist.blobs[url])
        real_read = body.read
        body.read = lambda n: reads.append(n) or real_read(n)
        return body

    def cancelled():
        asked.append(1)
        return len(asked) > 1
    with pytest.raises(gpu.Cancelled):
        gpu.ensure_libs(lambda s: None, cancelled, opener)
    assert len(reads) == 2  # 두 번째 조각에서 멈춤 — 끝까지 읽지 않음
    assert not gpu.libs_dir().exists() and not list(gpu.libs_dir().parent.glob("*.part-*"))


def test_broken_zip_and_missing_dll_are_errors(fake_redist, monkeypatch):
    a = fake_redist.packages[0]
    bad = b"not a zip" * 10
    monkeypatch.setattr(gpu, "PACKAGES", (gpu.Package(a.name, a.url, len(bad), hashlib.sha256(bad).hexdigest(), a.dlls),))
    with pytest.raises(gpu.GpuLibError, match="풀 수 없음"):
        gpu.ensure_libs(lambda s: None, lambda: False, lambda u, timeout: io.BytesIO(bad))
    monkeypatch.setattr(gpu, "PACKAGES", (gpu.Package(a.name, a.url, a.size, a.sha256, ("없는.dll",)),))
    with pytest.raises(gpu.GpuLibError, match="없는.dll"):
        gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener)
    assert not gpu.libs_dir().exists()


def test_progress_bytes_and_remove(fake_redist):
    seen = []
    gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener, on_bytes=lambda got, total: seen.append((got, total)))
    total = sum(p.size for p in fake_redist.packages)
    assert seen[-1] == (total, total) and seen[0][0] < total
    assert gpu.installed_size() > 0
    gpu.remove_libs()
    assert not gpu.libs_dir().exists() and gpu.installed_size() == 0


def test_half_done_folders_are_not_trusted(fake_redist):
    target = gpu.libs_dir()
    target.mkdir(parents=True)
    (target / "liba.dll").write_bytes(b"half")  # 표시 파일 없이 남은 폴더 — 풀다가 꺼진 것
    stale = target.parent / f"{target.name}.part-999"  # 한 시간 넘게 그대로인 것 = 받다 꺼진 것
    stale.mkdir()
    old = time.time() - 2 * 3600
    os.utime(stale, (old, old))
    busy = target.parent / f"{target.name}.part-998"  # 다른 프로세스가 지금 받는 중
    busy.mkdir()
    (busy / "a.zip").write_bytes(b"...")
    other_version = target.parent / "cublas12.0.0-cudnn9.0.0"  # 판을 올리기 전의 옛 폴더
    other_version.mkdir()
    gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener)
    assert (target / "liba.dll").read_bytes() == b"A" * 3000 and not stale.exists()
    assert busy.exists() and not other_version.exists()
    # 표시 파일이 있어도 DLL 이 빠졌으면(사용자가 지웠거나 목록이 늘었으면) 다시 받는다
    (target / "libb.dll").unlink()
    gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener)
    assert (target / "libb.dll").is_file() and len(fake_redist.calls) == 4


def test_not_enough_disk_is_found_before_downloading(fake_redist, monkeypatch):
    monkeypatch.setattr(gpu.shutil, "disk_usage", lambda p: NS(free=gpu.NEED_FREE - 1))
    with pytest.raises(gpu.GpuLibError, match="디스크 여유"):
        gpu.ensure_libs(lambda s: None, lambda: False, fake_redist.opener)
    assert fake_redist.calls == []


def test_choose_device(monkeypatch):
    monkeypatch.setattr(gpu, "_WINDOWS", False)  # Windows 밖: 받지 않고 GPU 를 먼저 해 본다
    assert gpu.choose(lambda s: None, lambda: False).devices == ("cuda", "cpu")

    monkeypatch.setattr(gpu, "_WINDOWS", True)
    monkeypatch.setattr(gpu, "ensure_libs", lambda *a: pytest.fail("GPU 가 없으면 받지 않는다"))
    monkeypatch.setattr(gpu, "probe_gpu", lambda: ("", "NVIDIA GPU 를 찾지 못함"))
    assert gpu.choose(lambda s: None, lambda: False) == gpu.Choice(("cpu",), "CPU — NVIDIA GPU 를 찾지 못함",
                                                                    reason="nogpu")

    monkeypatch.setattr(gpu, "probe_gpu", lambda: ("NVIDIA GeForce RTX 4090", ""))

    def offline(*a):
        raise OSError("연결 안 됨")
    monkeypatch.setattr(gpu, "ensure_libs", offline)
    got = gpu.choose(lambda s: None, lambda: False)
    assert got.devices == ("cpu",) and "GPU 라이브러리를 준비하지 못함" in got.note

    loaded = []
    monkeypatch.setattr(gpu, "ensure_libs", lambda *a: "폴더")
    monkeypatch.setattr(gpu, "load_libs", loaded.append)
    assert gpu.choose(lambda s: None, lambda: False) == gpu.Choice(("cuda", "cpu"), "GPU (NVIDIA GeForce RTX 4090)",
                                                                    name="NVIDIA GeForce RTX 4090")
    assert loaded == ["폴더"]


def test_pinned_packages_come_from_nvidia_with_a_hash():
    for p in gpu.PACKAGES:
        assert p.url.startswith("https://developer.download.nvidia.com/compute/")
        assert re.fullmatch(r"[0-9a-f]{64}", p.sha256) and p.size > 100 * 2**20 and p.dlls


@pytest.fixture
def fake_whisper(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("av")
    from test_stt import make_wav
    used = []

    class FakeModel:
        def __init__(self, name, device, compute_type):
            used.append(device)

        def transcribe(self, samples, **kw):
            return iter([NS(start=0.0, end=2.0, text="안녕하세요")]), NS(duration=2.0)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel))
    audio = tmp_path / "녹음.wav"
    make_wav(audio, 2.0)
    return NS(audio=audio, used=used)


def test_transcribe_reports_the_device_it_uses(fake_whisper, monkeypatch):
    lines = []
    monkeypatch.setattr(gpu, "choose", lambda on_status, cancelled: gpu.Choice(
        ("cpu",), "CPU — NVIDIA GPU 를 찾지 못함", reason="nogpu"))
    stt.transcribe_local(fake_whisper.audio, "small", lambda f: None, lambda: False, lines.append)
    assert fake_whisper.used == ["cpu"] and lines == [stt.Device("cpu", "CPU — NVIDIA GPU 를 찾지 못함", "", "nogpu")]

    lines.clear()
    fake_whisper.used.clear()
    monkeypatch.setattr(gpu, "choose", lambda on_status, cancelled: gpu.Choice(("cuda", "cpu"), "GPU (RTX)", name="RTX"))
    stt.transcribe_local(fake_whisper.audio, "small", lambda f: None, lambda: False, lines.append)
    assert fake_whisper.used == ["cuda"] and [(d.kind, d.name, str(d)) for d in lines] == [("gpu", "RTX", "GPU (RTX)")]

    # 사용자가 CPU 를 고르면 GPU 를 살피지도 받지도 않는다
    lines.clear()
    fake_whisper.used.clear()
    monkeypatch.setattr(gpu, "choose", lambda *a: pytest.fail("CPU 를 골랐는데 GPU 를 살핌"))
    stt.transcribe_local(fake_whisper.audio, "small", lambda f: None, lambda: False, lines.append, cpu_only=True)
    assert fake_whisper.used == ["cpu"] and [(d.kind, d.reason) for d in lines] == [("cpu", "chosen")]


def test_cancel_during_library_download_stops_the_transcription(fake_whisper, monkeypatch):
    def cancelled_choose(on_status, cancelled):
        raise gpu.Cancelled()
    monkeypatch.setattr(gpu, "choose", cancelled_choose)
    with pytest.raises(stt.Cancelled):
        stt.transcribe_local(fake_whisper.audio, "small", lambda f: None, lambda: True)
    assert fake_whisper.used == []
