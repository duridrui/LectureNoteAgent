"""로컬 받아쓰기를 GPU 로 — NVIDIA CUDA 라이브러리(cuBLAS·cuDNN) 준비 (Windows).

faster-whisper 가 쓰는 CTranslate2 는 GPU 에서 cuBLAS(CUDA 12)와 cuDNN 9 를 부른다. 두 라이브러리는 풀면
1.7GB 가 넘어 설치 파일에 넣지 않는다. 대신 NVIDIA GPU 가 있는 PC 에서 처음 로컬 받아쓰기를 할 때
NVIDIA 공식 배포처(developer.download.nvidia.com)에서 판을 고정한 zip 을 받아 크기와 SHA256 을 확인하고,
필요한 DLL 만 %LOCALAPPDATA%\\LectureNoteAgent\\cuda\\<판> 에 풀어 둔다. 다음부터는 받지 않는다.

예외 상황
- Windows 가 아님 → 받지 않는다. GPU 를 먼저 해 보고 안 되면 CPU (macOS·Linux 는 배포 대상이 아님).
- NVIDIA 드라이버(nvcuda.dll)나 GPU 가 없음, 드라이버가 CUDA 12 보다 오래됨 → 받지 않고 CPU.
- 디스크 여유가 모자람 → 받기 전에 알아채고 CPU.
- 받다가 끊김·크기나 해시가 다름·zip 이 깨짐 → 받던 파일과 풀던 폴더를 지우고 CPU. 다음 실행 때 다시 받는다.
- 받는 도중 사용자가 중지 → Cancelled (받던 파일은 지운다).
- 풀다가 앱이 꺼짐 → 임시 폴더에 다 푼 뒤 표시 파일을 쓰고 이름을 바꿔 자리에 놓으므로,
  반쯤 풀린 폴더를 '준비됨'으로 보지 않는다. 남은 임시 폴더는 다음 준비 때 지운다.
- 받은 DLL 을 올리지 못함(파일 손상 등) → CPU.
- cuDNN 은 CTranslate2 휠에 든 cudnn64_9.dll(9.10.2.21)과 판이 같아야 한다 → pyproject 에서 ctranslate2 판을
  고정해 짝을 맞추고, 그 판을 올릴 때 아래 PACKAGES 도 함께 바꾼다.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from . import paths

StatusFn = Callable[[str], None]
CancelFn = Callable[[], bool]

_WINDOWS = sys.platform == "win32"
_REDIST = "https://developer.download.nvidia.com/compute"
_MB = 1 << 20


class Cancelled(Exception):
    pass


class GpuLibError(Exception):
    pass


@dataclass(frozen=True)
class Package:
    name: str
    url: str
    size: int
    sha256: str
    dlls: tuple[str, ...]  # zip 의 bin/ 에서 꺼낼 파일


# 크기·해시는 배포처의 redistrib_<판>.json 에 적힌 값.
PACKAGES = (
    Package("cuBLAS 12.9.1",
            f"{_REDIST}/cuda/redist/libcublas/windows-x86_64/libcublas-windows-x86_64-12.9.1.4-archive.zip",
            549_755_186, "d534d98b0b453a98914dbf3adf47d7e84b55037abf02f87466439e1dcef581ed",
            ("cublas64_12.dll", "cublasLt64_12.dll")),
    # cudnn64_9.dll 은 CTranslate2 휠에도 같은 판이 들어 있어 보통 그쪽이 먼저 올라간다. 묶음에 그 파일이
    # 빠졌을 때를 위해 같은 판을 함께 꺼내 둔다(이미 올라간 같은 이름의 DLL 이 있으면 Windows 는 그것을 쓴다).
    Package("cuDNN 9.10.2",
            f"{_REDIST}/cudnn/redist/cudnn/windows-x86_64/cudnn-windows-x86_64-9.10.2.21_cuda12-archive.zip",
            683_336_095, "c1a4567d822ebda7373fa1f19255dff4942302de741f830160b6c7d1fb31af23",
            ("cudnn64_9.dll", "cudnn_adv64_9.dll", "cudnn_cnn64_9.dll", "cudnn_engines_precompiled64_9.dll",
             "cudnn_engines_runtime_compiled64_9.dll", "cudnn_graph64_9.dll", "cudnn_heuristic64_9.dll",
             "cudnn_ops64_9.dll")),
)
LIBS_VERSION = "cublas12.9.1-cudnn9.10.2"
# 받는 동안 가장 많이 차지하는 때(cuDNN zip + 먼저 푼 것 + 푸는 중)보다 넉넉히
NEED_FREE = 2700 * _MB
_READY = "ready.txt"
# 미리 올려 보는 DLL. 이것들이 올라오면 받은 파일이 쓸 만하다고 본다(나머지는 cuDNN 이 필요할 때 올린다).
_PROBE = ("cublasLt64_12.dll", "cublas64_12.dll", "cudnn_graph64_9.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll")
_CUDA_12 = 12000  # cuDriverGetVersion 값: 1000*주판 + 10*부판

_STALE_PART_SEC = 3600  # 이보다 오래 손대지 않은 임시 폴더만 '받다 꺼진 것'으로 보고 지운다

_loaded: dict[Path, Any] = {}  # 올린 폴더 → add_dll_directory 핸들(버려지지 않게 들고 있는다)
# 화면의 [받기]와 받아쓰기의 자동 받기가 한 프로세스에서 겹쳐도 한 번만 받게
_fetch_lock = threading.Lock()
_probed: tuple[str, str] | None = None


@dataclass(frozen=True)
class Choice:
    devices: tuple[str, ...]  # 해 볼 차례: ("cuda", "cpu") 또는 ("cpu",)
    note: str                 # 사람이 읽는 한 줄
    name: str = ""            # GPU 이름(GPU 로 할 때)
    reason: str = ""          # CPU 로만 할 때 그 까닭: "nogpu" | "nolib" (stt.Device 참고)


def choose(on_status: StatusFn, cancelled: CancelFn) -> Choice:
    """받아쓸 장치를 고른다. Windows 에서 GPU 가 있으면 라이브러리를 준비(필요하면 내려받기)한다."""
    if not _WINDOWS:
        return Choice(("cuda", "cpu"), "GPU")
    gpu, why_not = probe_gpu()
    if not gpu:
        return Choice(("cpu",), f"CPU — {why_not}", reason="nogpu")
    try:
        load_libs(ensure_libs(on_status, cancelled))
    except Cancelled:
        raise
    except (OSError, GpuLibError) as e:  # 연결·디스크·DLL 올리기(OSError) / 해시·zip(GpuLibError)
        return Choice(("cpu",), f"CPU — GPU 라이브러리를 준비하지 못함: {e}", reason="nolib")
    return Choice(("cuda", "cpu"), f"GPU ({gpu})", name=gpu)


def probe_gpu() -> tuple[str, str]:
    """NVIDIA 드라이버로 첫 GPU 이름을 읽는다. (이름, '') 또는 ('', 못 쓰는 이유).
    앱이 켜져 있는 동안 GPU 가 바뀌지는 않으므로 한 번만 묻는다."""
    global _probed
    if _probed is None:
        _probed = _probe_gpu() if _WINDOWS else ("", "Windows 가 아님")
    return _probed


def _probe_gpu() -> tuple[str, str]:
    import ctypes
    try:
        cuda = ctypes.WinDLL("nvcuda.dll")
    except OSError:
        return "", "NVIDIA GPU 드라이버가 없음"
    count, version = ctypes.c_int(0), ctypes.c_int(0)
    if cuda.cuInit(0) != 0 or cuda.cuDeviceGetCount(ctypes.byref(count)) != 0 or count.value < 1:
        return "", "NVIDIA GPU 를 찾지 못함"
    if cuda.cuDriverGetVersion(ctypes.byref(version)) != 0 or version.value < _CUDA_12:
        return "", "NVIDIA 드라이버가 오래됨(CUDA 12 이상 필요)"
    dev, buf = ctypes.c_int(0), ctypes.create_string_buffer(256)
    if cuda.cuDeviceGet(ctypes.byref(dev), 0) != 0 or cuda.cuDeviceGetName(buf, len(buf), dev) != 0:
        return "NVIDIA GPU", ""
    return buf.value.decode(errors="replace").strip() or "NVIDIA GPU", ""


def libs_dir() -> Path:
    return paths.cache_dir() / "cuda" / LIBS_VERSION


def is_ready(folder: Path) -> bool:
    """다 풀린 뒤 쓰는 표시 파일이 있고, 정해 둔 DLL 이 하나도 빠지지 않았는지."""
    return (folder / _READY).is_file() and all((folder / name).is_file() for p in PACKAGES for name in p.dlls)


DOWNLOAD_SIZE = sum(p.size for p in PACKAGES)  # 받는 양(바이트) — 화면의 '약 1.1 GB'


def installed_size(folder: Path | None = None) -> int:
    """받아 둔 라이브러리가 디스크에서 차지하는 바이트(없으면 0)."""
    folder = folder or libs_dir()
    return sum(p.stat().st_size for p in folder.iterdir() if p.is_file()) if is_ready(folder) else 0


def remove_libs() -> None:
    """[지우기] — 받아 둔 라이브러리 폴더를 지운다. 이 프로세스가 이미 올린 DLL 은 Windows 가 잠가 지울 수 없다."""
    folder = libs_dir()
    if folder in _loaded:
        raise GpuLibError("이번 실행에서 이미 쓰고 있어 지금은 지울 수 없음 — 앱을 다시 연 뒤 지워요")
    with _fetch_lock:
        if folder.exists():
            shutil.rmtree(folder)


def ensure_libs(on_status: StatusFn, cancelled: CancelFn,
                opener: Callable[..., Any] = urllib.request.urlopen,
                on_bytes: Callable[[int, int], None] | None = None) -> Path:
    """라이브러리 폴더를 돌려준다. 없으면 받아서 푼다. on_bytes(받은 양, 전체) 는 화면의 막대용."""
    target = libs_dir()
    if is_ready(target):
        return target
    with _fetch_lock:
        if is_ready(target):  # 기다리는 동안 다른 쪽이 다 받았다
            return target
        return _fetch(target, on_status, cancelled, opener, on_bytes or (lambda got, total: None))


def _fetch(target: Path, on_status: StatusFn, cancelled: CancelFn, opener: Callable[..., Any],
           on_bytes: Callable[[int, int], None]) -> Path:
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    _remove_stale_parts(parent, target.name)
    free = shutil.disk_usage(parent).free
    if free < NEED_FREE:
        raise GpuLibError(f"디스크 여유가 모자람({free / 2**30:.1f}GB 남음, {NEED_FREE / 2**30:.1f}GB 필요)")
    work = parent / f"{target.name}.part-{os.getpid()}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        done, total = 0, sum(p.size for p in PACKAGES)
        for pkg in PACKAGES:
            archive = work / PurePosixPath(pkg.url).name
            _download(pkg, archive, on_status, cancelled, opener, lambda got, base=done: on_bytes(base + got, total))
            done += pkg.size
            on_status(f"GPU 라이브러리 푸는 중 — {pkg.name}")
            _extract(pkg, archive, work, cancelled)
            archive.unlink()
        (work / _READY).write_text(
            "\n".join([LIBS_VERSION, *(f"{p.name} {p.url} sha256={p.sha256}" for p in PACKAGES)]) + "\n",
            encoding="utf-8")
        if target.exists():  # 표시 파일이 없는(덜 된) 옛 폴더
            shutil.rmtree(target)
        work.replace(target)
    finally:
        shutil.rmtree(work, ignore_errors=True)  # 다 됐으면 이미 옮겨져 없다
    # 판을 올렸으면 옛 판 폴더는 더 쓰지 않는다(1.7GB 가 제거 때까지 남지 않게)
    for old in parent.iterdir():
        if old.is_dir() and old != target and ".part-" not in old.name:
            shutil.rmtree(old, ignore_errors=True)
    return target


def _remove_stale_parts(parent: Path, name: str) -> None:
    """지난번에 받다 꺼진 임시 폴더를 지운다. 다른 프로세스(앱과 명령줄을 같이 켠 경우)가 지금 받고 있는
    폴더는 파일이 계속 바뀌므로, 한 시간 넘게 아무것도 바뀌지 않은 것만 지운다."""
    import time
    now = time.time()
    for old in parent.glob(f"{name}.part-*"):
        try:
            newest = max([old.stat().st_mtime, *(p.stat().st_mtime for p in old.iterdir())])
        except OSError:
            continue
        if now - newest > _STALE_PART_SEC:
            shutil.rmtree(old, ignore_errors=True)


def _download(pkg: Package, dest: Path, on_status: StatusFn, cancelled: CancelFn,
              opener: Callable[..., Any], on_bytes: Callable[[int], None] = lambda got: None) -> None:
    digest, got, shown = hashlib.sha256(), 0, -1
    total_mb = pkg.size // _MB
    with opener(pkg.url, timeout=60) as resp, open(dest, "wb") as out:
        while chunk := resp.read(_MB):
            if cancelled():
                raise Cancelled()
            out.write(chunk)
            digest.update(chunk)
            got += len(chunk)
            on_bytes(got)
            if got // (8 * _MB) != shown:  # 화면 글을 8MB 마다만 바꾼다
                shown = got // (8 * _MB)
                on_status(f"GPU 라이브러리 내려받는 중 — {pkg.name} {got // _MB:,} / {total_mb:,}MB")
    if got != pkg.size:
        raise GpuLibError(f"{pkg.name} 을 끝까지 받지 못함({got:,} / {pkg.size:,}바이트)")
    if digest.hexdigest() != pkg.sha256:
        raise GpuLibError(f"{pkg.name} 의 SHA256 이 배포처에 적힌 값과 다름")


def _extract(pkg: Package, archive: Path, out: Path, cancelled: CancelFn) -> None:
    """zip 의 bin/ 에서 정해 둔 DLL 과 라이선스만 꺼낸다. 이름은 우리 목록에서 오므로 zip 안 경로가 밖으로 새지 않는다."""
    try:
        with zipfile.ZipFile(archive) as z:
            by_name: dict[str, str] = {}
            for member in z.namelist():
                p = PurePosixPath(member)
                if p.parent.name == "bin" or (p.name == "LICENSE" and len(p.parts) == 2):
                    by_name[p.name] = member
            for name in pkg.dlls:
                if cancelled():
                    raise Cancelled()
                if name not in by_name:
                    raise GpuLibError(f"{pkg.name} 묶음에 {name} 이 없음")
                with z.open(by_name[name]) as src, open(out / name, "wb") as dst:
                    shutil.copyfileobj(src, dst, _MB)
            if "LICENSE" in by_name:
                (out / f"LICENSE-{pkg.name.split()[0]}.txt").write_bytes(z.read(by_name["LICENSE"]))
    except zipfile.BadZipFile as e:
        raise GpuLibError(f"{pkg.name} zip 을 풀 수 없음({e})") from e


def load_libs(folder: Path) -> None:
    """받은 DLL 을 CTranslate2 가 찾을 수 있게 한다. 같은 폴더는 한 번만."""
    if folder in _loaded:
        return
    import ctypes
    # CTranslate2 는 cuBLAS 를 필요할 때 이름으로 올리고, cuDNN 의 cudnn64_9.dll 은 나머지 cudnn_*.dll 을 이름으로
    # 올린다. 어느 찾기 방식이든 닿게 DLL 폴더 목록과 PATH 양쪽에 넣고, 몇 개는 미리 올려 쓸 만한지 확인한다.
    handle = os.add_dll_directory(str(folder))
    os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"
    for name in _PROBE:
        ctypes.WinDLL(str(folder / name))  # 실패하면 OSError → choose() 가 CPU 로
    _loaded[folder] = handle
