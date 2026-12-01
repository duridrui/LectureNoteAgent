"""받아쓰기 — 로컬 Whisper(PC GPU) 또는 Groq Whisper API.

예외 상황
- 소리 트랙이 없는 파일 / 열 수 없는 파일 → SttError 로 알린다.
- Groq 는 파일 하나 25MB 상한 → 16kHz 모노 WAV 8분 조각(약 15MB)으로 잘라 보내고 시각을 이어 붙인다.
- 로컬 Whisper 가 설치 안 됨 → 설치 안내. GPU 가 없으면 CPU(int8)로 느리게라도 돈다.
  GPU 에 쓸 CUDA 라이브러리는 gpu.py 가 준비하고(처음 한 번 내려받음), 어느 장치로 받아쓰는지 한 줄로 알린다.
- Whisper 는 조용한 구간에서 같은 말을 되풀이하는 환각이 있어 연속 반복은 걷어낸다.
"""

from __future__ import annotations

import io
import wave
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import gpu
from .transcript import Segment

ProgressFn = Callable[[float], None]  # 0.0~1.0
CancelFn = Callable[[], bool]


@dataclass(frozen=True)
class Device:
    """받아쓰는 장치와 그 준비 상황. text 는 사람이 읽는 한 줄("GPU (…)", "CPU — 이유", 내려받는 중 …).

    kind: "gpu" | "cpu" | "download"(GPU 라이브러리를 받는 중)
    reason(CPU 일 때): "chosen"(사용자가 고름) | "nogpu"(GPU·드라이버 없음) | "nolib"(라이브러리를 못 받았거나 GPU 로 실패)
    """
    kind: str
    text: str
    name: str = ""
    reason: str = ""

    def __str__(self) -> str:
        return self.text


DeviceFn = Callable[[Device], None]

AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".flac", ".ogg", ".webm", ".mp4", ".aac", ".wma"}
_RATE = 16000
_CHUNK_SEC = 8 * 60


class SttError(Exception):
    pass


class Cancelled(Exception):
    pass


def audio_duration(path: Path) -> float:
    import av
    try:
        with av.open(str(path)) as c:
            if c.duration:
                return c.duration / 1_000_000  # av.time_base
            stream = next((s for s in c.streams if s.type == "audio"), None)
            if stream is not None and stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
    except Exception as e:  # PyAV 는 형식마다 다른 예외를 낸다
        raise SttError(f"녹음 파일을 열 수 없습니다: {path.name} ({e})") from e
    return 0.0


def _iter_pcm(path: Path) -> Iterator[bytes]:
    """녹음을 16kHz 모노 16bit PCM 으로 풀어 조금씩 내놓는다."""
    import av
    try:
        container = av.open(str(path))
    except Exception as e:
        raise SttError(f"녹음 파일을 열 수 없습니다: {path.name} ({e})") from e
    with container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise SttError(f"소리 트랙이 없는 파일입니다: {path.name}")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=_RATE)
        for frame in container.decode(stream):
            for f in resampler.resample(frame):
                yield bytes(f.planes[0])[: f.samples * 2]
        for f in resampler.resample(None):  # 남은 것 비우기
            yield bytes(f.planes[0])[: f.samples * 2]


def iter_wav_chunks(path: Path, chunk_sec: int = _CHUNK_SEC) -> Iterator[tuple[float, bytes]]:
    """녹음을 16kHz 모노 16bit WAV 조각으로 자른다. (조각 시작 초, WAV 바이트)."""
    limit = chunk_sec * _RATE * 2  # 바이트
    buf = bytearray()
    start = 0.0
    for pcm in _iter_pcm(path):
        buf.extend(pcm)
        while len(buf) >= limit:
            yield start, _wav(bytes(buf[:limit]))
            del buf[:limit]
            start += chunk_sec
    if len(buf) > _RATE * 2:  # 1초 미만 꼬리는 버린다
        yield start, _wav(bytes(buf))


def decode_samples(path: Path) -> Any:
    """녹음 전체를 Whisper 가 받는 모양(16kHz 모노, -1~1 float32 numpy 배열)으로 푼다.

    faster-whisper 에 파일 경로를 주면 그 안에서 PyAV 로 풀지만, 그 코드는 PyAV 판에 따라 깨진다
    (없어진 인자를 넘김). 조각 내기와 같은 우리 코드로 풀어 배열을 넘기면 판 조합에 기대지 않는다.
    """
    import numpy as np
    pcm = b"".join(_iter_pcm(path))
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    samples /= 32768.0  # 제자리에서 나눈다 — 긴 녹음에서 배열 사본을 하나 더 만들지 않게
    return samples


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def drop_repeats(segments: list[Segment], max_repeat: int = 2) -> list[Segment]:
    """같은 문장이 max_repeat 번 넘게 이어지면 나머지는 버린다(Whisper 환각)."""
    out: list[Segment] = []
    run = 0
    for s in segments:
        same = bool(out) and s.text.strip() == out[-1].text.strip()
        run = run + 1 if same else 1
        if run <= max_repeat:
            out.append(s)
    return out


def transcribe_groq(path: Path, api_key: str, model: str, on_progress: ProgressFn,
                    cancelled: CancelFn) -> list[Segment]:
    if not api_key:
        raise SttError("Groq API 키가 없습니다. 설정에서 넣거나 '내 PC에서' 받아쓰기를 고르세요.")
    import openai
    client = openai.OpenAI(base_url="https://api.groq.com/openai/v1", api_key=api_key, max_retries=4, timeout=300)
    total = audio_duration(path) or 1.0
    segments: list[Segment] = []
    for offset, wav in iter_wav_chunks(path):
        if cancelled():
            raise Cancelled()
        try:
            resp = client.audio.transcriptions.create(
                file=("chunk.wav", wav, "audio/wav"), model=model, language="ko",
                response_format="verbose_json", timestamp_granularities=["segment"])
        except openai.AuthenticationError as e:
            raise SttError("Groq API 키가 맞지 않습니다.") from e
        except openai.APIError as e:
            raise SttError(f"Groq 받아쓰기 오류: {e}") from e
        for seg in _field(resp, "segments") or []:
            segments.append(Segment(offset + float(_field(seg, "start")), offset + float(_field(seg, "end")),
                                    str(_field(seg, "text") or "").strip()))
        on_progress(min(1.0, (offset + _CHUNK_SEC) / total))
    return drop_repeats(segments)


def transcribe_local(path: Path, model_name: str, on_progress: ProgressFn, cancelled: CancelFn,
                     on_device: DeviceFn = lambda dev: None, cpu_only: bool = False) -> list[Segment]:
    """cpu_only: 사용자가 CPU 를 고른 경우 — GPU 를 살피지도, 라이브러리를 받지도 않는다."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise SttError("로컬 Whisper(faster-whisper)가 설치되어 있지 않습니다. "
                       "설정에서 'Groq' 받아쓰기를 고르거나 설치판을 써 주세요.") from e
    samples = decode_samples(path)
    if len(samples) < _RATE:
        raise SttError(f"녹음이 너무 짧거나 소리가 없습니다: {path.name}")
    if cpu_only:
        choice = gpu.Choice(("cpu",), "CPU", reason="chosen")
    else:
        try:
            choice = gpu.choose(lambda text: on_device(Device("download", text)), cancelled)
        except gpu.Cancelled as e:
            raise Cancelled() from e
    on_device(Device("gpu" if choice.devices[0] == "cuda" else "cpu", choice.note, choice.name, choice.reason))
    if choice.devices[0] == "cuda":
        try:
            return _transcribe_with(WhisperModel, model_name, "cuda", samples, on_progress, cancelled)
        except (Cancelled, SttError):
            raise
        except Exception as e:
            # GPU 로 못 한 경우. CUDA 라이브러리(cuBLAS·cuDNN)가 없거나 맞지 않으면 모델을 만들 때가 아니라
            # 받아쓰기를 시작할 때 실패하기도 해서, 어느 쪽이든 CPU 로 처음부터 다시 한다.
            on_progress(0.0)
            on_device(Device("cpu", f"CPU — GPU 로 받아쓰지 못함: {type(e).__name__}: {str(e)[:120]}",
                             reason="nolib"))
    try:
        return _transcribe_with(WhisperModel, model_name, "cpu", samples, on_progress, cancelled)
    except (Cancelled, SttError):
        raise
    except Exception as e:
        # 모델을 처음 쓸 때는 인터넷으로 내려받는다. 그 실패일 때만 인터넷 이야기를 붙인다(다른 오류를 인터넷 탓으로 읽지 않게).
        offline = any(word in f"{type(e).__name__} {e}".lower() for word in ("connect", "offline", "hub", "timeout", "resolve"))
        hint = f" Whisper 모델 '{model_name}' 은 처음 한 번 인터넷으로 받아야 합니다." if offline else ""
        raise SttError(f"받아쓰지 못했습니다: {type(e).__name__}: {e}.{hint}") from e


def _transcribe_with(cls: Any, model_name: str, device: str, samples: Any, on_progress: ProgressFn,
                     cancelled: CancelFn) -> list[Segment]:
    model = cls(model_name, device=device, compute_type="float16" if device == "cuda" else "int8")
    # 말소리 구간 걸러내기(VAD)는 쓰지 않는다. 강의실 뒤에서 녹음한 작은 소리를 '소리 없음'으로 보고
    # 20분 가운데 1분도 남기지 않는 일이 있었다(문턱을 낮추거나 음량을 맞춰도 절반 넘게 버림).
    # 앞 문장을 다음 구간의 실마리로 넘기지 않는 것은 조용한 구간에서 생긴 엉뚱한 문장이 뒤로 번지지 않게 하려는 것.
    seg_iter, info = model.transcribe(samples, language="ko", beam_size=5, vad_filter=False,
                                      condition_on_previous_text=False)
    total = float(getattr(info, "duration", 0) or 0) or 1.0
    segments: list[Segment] = []
    for s in seg_iter:  # 제너레이터 — 도는 동안 실제로 받아쓴다
        if cancelled():
            raise Cancelled()
        segments.append(Segment(float(s.start), float(s.end), s.text.strip()))
        on_progress(min(1.0, s.end / total))
    return drop_repeats(segments)


def _field(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
