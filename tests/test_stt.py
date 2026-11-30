"""받아쓰기 준비 — 긴 녹음 자르기와 시작 전에 걸러야 하는 입력 (docs/design.md 8절)."""

import io
import math
import struct
import wave

import pytest

from lecture_note_agent import stt

pytest.importorskip("av")
GROQ_FILE_LIMIT = 25 * 1024 * 1024  # Groq 받아쓰기 API 의 파일 크기 상한


def make_wav(path, seconds: float, rate: int = 8000) -> None:
    """작은 사인파 WAV — 앱이 16kHz 모노로 바꿔 읽는지도 함께 본다."""
    frames = b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(int(seconds * rate)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)


def test_long_audio_is_cut_into_chunks(tmp_path):
    path = tmp_path / "녹음.wav"
    make_wav(path, 5.5)
    chunks = list(stt.iter_wav_chunks(path, chunk_sec=2))
    assert [start for start, _ in chunks] == [0.0, 2.0, 4.0]
    for _, data in chunks[:2]:
        with wave.open(io.BytesIO(data)) as w:  # 조각마다 그대로 보낼 수 있는 16kHz 모노 WAV
            assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
            assert w.getnframes() == 2 * 16000
    assert stt.audio_duration(path) == pytest.approx(5.5, abs=0.1)


def test_tail_shorter_than_a_second_is_dropped(tmp_path):
    path = tmp_path / "녹음.wav"
    make_wav(path, 2.5)
    assert [start for start, _ in stt.iter_wav_chunks(path, chunk_sec=2)] == [0.0]


def test_default_chunk_fits_under_the_groq_file_limit():
    chunk_bytes = stt._CHUNK_SEC * stt._RATE * 2 + 44  # 16bit 모노 + WAV 머리
    assert chunk_bytes < GROQ_FILE_LIMIT


def test_bad_audio_and_missing_key_are_reported_before_any_upload(tmp_path):
    not_audio = tmp_path / "가짜.m4a"
    not_audio.write_text("녹음이 아님", encoding="utf-8")
    with pytest.raises(stt.SttError, match="열 수 없습니다"):
        list(stt.iter_wav_chunks(not_audio))
    with pytest.raises(stt.SttError, match="Groq API 키가 없습니다"):
        stt.transcribe_groq(not_audio, "", "whisper-large-v3-turbo", lambda f: None, lambda: False)


def test_local_whisper_falls_back_to_cpu_when_gpu_fails_mid_run(tmp_path, monkeypatch):
    """CUDA 라이브러리가 없으면 모델은 만들어지고 받아쓰는 도중에 실패한다 — 그때도 CPU 로 처음부터 다시 한다."""
    import sys
    import types
    from types import SimpleNamespace as NS

    used = []

    class FakeModel:
        def __init__(self, name, device, compute_type):
            self.device = device
            used.append((device, compute_type))

        def transcribe(self, path, **kw):
            def segments():
                if self.device == "cuda":
                    raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                yield NS(start=0.0, end=2.0, text=" 안녕하세요 ")
            return segments(), NS(duration=2.0)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel))
    progress = []
    segs = stt.transcribe_local(tmp_path / "녹음.m4a", "small", progress.append, lambda: False)
    assert [s.text for s in segs] == ["안녕하세요"]
    assert used == [("cuda", "float16"), ("cpu", "int8")] and progress[0] == 0.0

    class Broken(FakeModel):
        def transcribe(self, path, **kw):
            raise OSError("모델을 받을 수 없음")
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Broken))
    with pytest.raises(stt.SttError, match="받아쓰지 못했습니다"):
        stt.transcribe_local(tmp_path / "녹음.m4a", "small", lambda f: None, lambda: False)
