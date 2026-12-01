"""앱이 쓰는 폴더 위치.

두 곳을 일부러 나눈다.
- 강의 폴더(문서\\LectureNoteAgent\\<강의 이름>): 에이전트(MCP)가 읽고 쓰는 곳.
- 설정 폴더(%APPDATA%\\LectureNoteAgent): API 키가 든 설정 파일. 에이전트가 절대 닿지 않는다.
설정 파일이 강의 폴더 안에 있으면 LLM이 키를 읽을 수 있으므로 섞지 않는다.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from . import APP_NAME

# Windows 파일 이름에 못 쓰는 글자와 예약 이름
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_MAX_NAME = 80


def documents_dir() -> Path:
    """사용자 '문서' 폴더. Windows 는 OneDrive 로 옮겨졌을 수 있어 시스템에 직접 묻는다."""
    if sys.platform == "win32":
        found = _windows_known_documents()
        if found:
            return found
    return Path.home() / "Documents"


def _windows_known_documents() -> Path | None:
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        u = UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")  # FOLDERID_Documents
        guid = GUID(u.fields[0], u.fields[1], u.fields[2],
                    (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except (OSError, AttributeError, ValueError):
        return None


def data_root() -> Path:
    """강의 폴더들이 모이는 곳: 문서\\LectureNoteAgent"""
    return documents_dir() / APP_NAME


def config_dir() -> Path:
    """설정 파일 폴더. 강의 폴더와 다른 곳이어야 한다(위 모듈 설명)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_NAME


def cache_dir() -> Path:
    """다시 받을 수 있는 큰 파일(GPU 라이브러리 등)을 두는 곳. 사용자 자료가 아니므로 설정과 따로 둔다.

    Windows 는 다른 PC 로 옮겨 다니지 않는 %LOCALAPPDATA% 를 쓴다(%APPDATA% 는 로밍 대상이라 큰 파일을 두지 않는다).
    """
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / APP_NAME


def safe_folder_name(name: str) -> str:
    """사용자가 적은 강의 이름을 Windows 에서도 안전한 폴더 이름으로 바꾼다.

    - 못 쓰는 글자는 '_' 로, 앞뒤 공백·끝 마침표는 지운다(Windows 가 끝 마침표를 잘라 다른 폴더가 됨).
    - 예약 이름(CON 등)은 뒤에 '_' 를 붙인다.
    - 비면 '강의' 로.
    """
    cleaned = _INVALID_CHARS.sub("_", name).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)[:_MAX_NAME].rstrip(". ")
    if not cleaned:
        return "강의"
    if cleaned.split(".")[0].upper() in _RESERVED:
        cleaned += "_"
    return cleaned


def lecture_dir(lecture_name: str) -> Path:
    """강의 하나의 폴더. 에이전트가 쓸 수 있는 유일한 폴더가 된다."""
    return data_root() / safe_folder_name(lecture_name)
