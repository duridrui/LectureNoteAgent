# 제3자 구성 요소 고지 (Third-Party Notices)

LectureNote Agent 자체의 코드는 GPL-3.0-or-later 로 배포한다([LICENSE](LICENSE)).
설치 파일(`LectureNoteAgent-Setup-0.1.0.exe`)에는 아래 구성 요소가 함께 들어 있고, 각 구성 요소는 자기 라이선스를 따른다.
설치 파일 전체는 GPL-3.0-or-later 조건으로 배포한다. 함께 든 FFmpeg 가 GPL 구성 요소(x264·x265)와 묶여 있기 때문이다.

판(버전)은 0.1.0 설치 파일을 만든 환경 기준이다.

## 1. FFmpeg · x264 · x265 (GPL)

녹음 파일을 풀고 자르는 데 PyAV 를 쓰고, PyAV 의 윈도우용 배포판(휠)에 FFmpeg 가 함께 들어 있다.
설치 폴더의 `_internal\av.libs\` 에 있는 DLL 들이 그것이다. 앱은 이 가운데 소리 풀기와 리샘플 기능만 쓴다.

| 이름 | 판 | 라이선스 | 소스 |
|---|---|---|---|
| FFmpeg (avcodec·avformat·avutil·avfilter·avdevice·swresample·swscale) | 9.0.2 | LGPL-3.0-or-later 로 설정해 빌드한 것이지만 x264·x265 와 묶여 GPL-3.0-or-later 조건을 따른다 | `ffmpeg-9.0.2.tar.xz` — <https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz> |
| x264 (libx264) | b35605ace3ddf7c1a5d67a2eb553f034aef41d55 | GPL-2.0-or-later | `x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55.tar.bz2` — <https://code.videolan.org/videolan/x264> |
| x265 (libx265) | 4.3 | GPL-2.0-or-later | `x265_4.3.tar.gz` — <https://github.com/Multicorewareinc/x265/releases/tag/4.3> |

- 이 세 가지와 FFmpeg 안에 묶인 LAME 의 소스 묶음, 그리고 빌드 스크립트는 설치 파일을 올린 [Releases](https://github.com/duridrui/LectureNoteAgent/releases/tag/v0.1.0) 에 함께 올려 둔다.
- 빌드 스크립트와 패치: [PyAV-Org/pyav-ffmpeg](https://github.com/PyAV-Org/pyav-ffmpeg/tree/9.0.2-1) 의 9.0.2-1 판(`pyav-ffmpeg-9.0.2-1.tar.gz`). `scripts/build-ffmpeg.py` 와 `scripts/pkg.py` 가 각 소스의 주소·해시와 빌드 옵션을 정하고, `patches/` 에 적용한 패치가 있다.
- FFmpeg 빌드 옵션(DLL 에 적힌 것): `--enable-version3 --enable-libx264 --enable-libx265 --enable-libdav1d --enable-libmp3lame --enable-libopus --enable-libsvtav1 --enable-libvmaf --enable-libvpx --enable-libwebp --enable-zlib --enable-mediafoundation --enable-nvenc --enable-nvdec --enable-amf --enable-libvpl --enable-shared` 등.
- 소스 묶음의 SHA256

| 파일 | SHA256 |
|---|---|
| `ffmpeg-9.0.2.tar.xz` | `8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e` |
| `x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55.tar.bz2` | `6eeb82934e69fd51e043bd8c5b0d152839638d1ce7aa4eea65a3fedcf83ff224` |
| `x265_4.3.tar.gz` | `83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121` |
| `lamer-3.101.0.tar.gz` (LAME, 아래 2절) | `506d8a6e855f59151a5407d848557f9ac10acad6ff61718c7b0b3441221bfe72` |
| `pyav-ffmpeg-9.0.2-1.tar.gz` | `f1d1cce5b20eba71675c1c5efdd90105f79223d40abcad2cd12a0735a0379c2e` |

GPL-3.0 전문은 [LICENSE](LICENSE) 에 있고, 설치 폴더에도 `LICENSE.txt` 로 들어 있다.

## 2. FFmpeg 와 함께 든 그 밖의 라이브러리

`_internal\av.libs\` 에 함께 있는 것들이다. dav1d 부터 libvpl 까지는 소스 주소와 판이 위 빌드 스크립트(`scripts/pkg.py`)에 있다. libiconv · zlib · GCC 런타임 · libwinpthread 는 빌드 도구(MSYS2 mingw-w64)에 든 DLL 이 그대로 들어온 것이다.

| 이름 | 판 | 라이선스 |
|---|---|---|
| dav1d | 1.5.4 | BSD-2-Clause |
| LAME (libmp3lame, avcodec 안에 묶여 있어 따로 DLL 이 없다. 소스: <https://github.com/basswood-io/lamer/archive/refs/tags/v3.101.0.tar.gz>) | 3.101 | LGPL-2.0-or-later |
| Opus | 1.6.1 | BSD-3-Clause |
| SVT-AV1 | 4.2.0 | BSD-3-Clause-Clear |
| libvpx | 1.17.0 | BSD-3-Clause |
| libwebp (libsharpyuv 포함) | 1.6.0 | BSD-3-Clause |
| libvmaf | 3.2.1 | BSD-2-Clause-Patent |
| libvpl | 2.16.0 | MIT |
| libiconv (소스 묶음 `libiconv-1.19.tar.gz` 와 MSYS2 소스 꾸러미 `mingw-w64-libiconv-1.19-1.src.tar.zst` 를 Releases 에 함께 올려 둔다) | 1.19 | LGPL-2.1-or-later |
| zlib | — | Zlib |
| libgcc · libstdc++ (GCC 런타임) | — | GPL-3.0-or-later (GCC Runtime Library Exception) |
| libwinpthread (mingw-w64) | — | MIT · BSD-3-Clause |

## 3. 실행 환경과 그 밖의 프로그램

| 이름 | 판 | 라이선스 | 비고 |
|---|---|---|---|
| Python | 3.12 | PSF-2.0 | 실행 환경. OpenSSL(Apache-2.0)·SQLite(Public Domain)·libffi(MIT) 등이 함께 든다 |
| Node.js | 24.22.3 | MIT 와 그 안에 든 구성 요소의 라이선스 | filesystem MCP 서버를 돌리는 따로 도는 프로그램. 설치 폴더 `_internal\node\LICENSE` |
| @modelcontextprotocol/server-filesystem | 2.4.1 | MIT·Apache-2.0 | 하위 의존성과 판은 `installer/mcp-server/package-lock.json`, 각 라이선스는 `_internal\node\node_modules\` 아래 |
| PDFium | pypdfium2 5.15.2 에 든 것 | BSD-3-Clause·Apache-2.0 등 | PDF 읽기 |
| Microsoft Edge WebView2 로더 | pywebview 6.2.1 에 든 것 | Microsoft 재배포 조건 | 화면 창 |
| PyInstaller 부트로더 | 6.22.3 | GPL-2.0-or-later (묶은 앱에는 예외 적용) | 실행 파일 |

NVIDIA cuBLAS·cuDNN 은 설치 파일에 들어 있지 않다. GPU 받아쓰기를 켤 때 앱이 NVIDIA 배포처에서 받아 사용자 PC 에 둔다(NVIDIA 소프트웨어 라이선스).

## 4. 파이썬 패키지

설치 파일을 만들 때 PyInstaller 가 모은 패키지다. 라이선스 원문은 각 프로젝트 저장소에 있고, 일부는 설치 폴더 `_internal\<이름>-<판>.dist-info\licenses\` 에도 들어 있다.

| 이름 | 판 | 라이선스 |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anthropic | 2.15.0 | Apache-2.0 |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| av | 19.0.2 | BSD-3-Clause |
| bottle | 0.13.5 | MIT |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| clr-loader | 0.3.1 | MIT |
| colorama | 0.4.6 | BSD-3-Clause |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| ctranslate2 | 4.9.1 | MIT |
| docstring-parser | 0.18.0 | MIT |
| faster-whisper | 1.2.1 | MIT |
| filelock | 4.3.2 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| hf-xet | 1.8.0 | Apache-2.0 |
| httpcore2 | 2.17.0 | BSD-3-Clause |
| httpx2 | 2.17.0 | BSD-3-Clause |
| huggingface-hub | 2.5.0 | Apache-2.0 |
| idna | 3.20 | BSD-3-Clause |
| jiter | 0.19.0 | MIT |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| mcp | 2.3.0 | MIT |
| mcp-types | 2.3.0 | MIT |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.32.0 | MIT |
| openai | 3.60.0 | Apache-2.0 |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| proxy-tools | 0.1.0 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pypdfium2 | 5.15.2 | BSD-3-Clause 또는 Apache-2.0 (함께 든 PDFium 은 BSD-3-Clause·Apache-2.0 등) |
| python-multipart | 0.0.34 | Apache-2.0 |
| pythonnet | 3.2.1 | MIT |
| pywebview | 6.2.1 | BSD-3-Clause |
| pywin32 | 312 | PSF-2.0 |
| pyyaml | 6.0.4 | MIT |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| setuptools | 84.2.1 | MIT |
| sniffio | 1.3.1 | MIT OR Apache-2.0 |
| sse-starlette | 3.7.1 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| tokenizers | 0.23.3 | Apache-2.0 |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| uvicorn | 0.55.0 | BSD-3-Clause |
