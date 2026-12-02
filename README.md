<div align="center">

# 📝 강의 노트 에이전트 (LectureNote Agent)

강의 녹음과 강의 PDF를 넣으면 LLM 에이전트가 도구를 골라 쓰며<br>
강의 노트와 예상 문제를 만들어 주는 윈도우 데스크톱 앱

![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LLM](https://img.shields.io/badge/LLM-Claude%20%7C%20Groq%20%7C%20Ollama-8A63D2)
![MCP](https://img.shields.io/badge/MCP-filesystem-2E7D32)
![License](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)

<img src="docs/img/app_input.png" width="49%" alt="넣기 화면"> <img src="docs/img/app_progress.png" width="49%" alt="진행 화면">

</div>

<br>


## 📑 목차 (Contents)

[개요](#-개요-overview) · [주요 기능](#-주요-기능-key-features) · [사용 기술](#-사용-기술-tech-stack) · [실행 방법](#️-실행-방법-getting-started) · [모델과 키](#-모델과-키-models--keys) · [넣는 것과 나오는 것](#-넣는-것과-나오는-것-input--output) · [실행 결과](#-실행-결과-results) · [화면 시안](#-화면-시안-mockups) · [알려진 한계](#️-알려진-한계-limitations) · [개발 방법](#-개발-방법-how-it-was-built) · [출처](#-출처-credits) · [라이선스](#-라이선스-license)

<br>


## 🔎 개요 (Overview)

* 프로그램명: **강의 노트 에이전트 (LectureNote Agent)**
* 불편: 강의 녹음을 다시 듣고 정리하는 데 시간이 많이 들고, 녹음만으로 만든 노트는 틀린다.
* 해결: 녹음(교수님이 말한 것)과 강의 PDF(슬라이드에 쓰인 것)를 에이전트가 대조해 노트와 예상 문제를 만든다.
* 방식: Agent — LLM이 상황을 보고 받아쓰기 · PDF 읽기 · filesystem MCP 중 무엇을 쓸지 고른다.
  순서를 코드에 박은 Workflow로 두지 않은 것은, 도구가 실패하거나 결과가 빠졌을 때 무엇을 다시 할지를 LLM이 정하게 하려는 것이다([설계 문서](docs/design.md) 3절).
* 동작 환경: 윈도우 10/11(64비트, 확인은 윈도우 11). 화면은 Edge WebView2 런타임으로 그린다(윈도우 11에는 들어 있고, 윈도우 10에 없으면 Microsoft에서 받는다).

```mermaid
flowchart TD
    U["사용자<br/>녹음 파일 + 강의 PDF(선택) + 강의 이름"] --> IN["① 넣기 화면"]
    IN --> AG{{"에이전트 루프<br/>LLM이 다음 행동을 고른다<br/>(Claude Haiku 5.5 / Groq / Ollama Qwen 중 설정에서 하나)"}}

    AG -- "도구 호출" --> T1["받아쓰기 도구<br/>transcribe_audio · transcript_sections<br/>로컬 Whisper 또는 Groq Whisper"]
    AG -- "도구 호출" --> T2["PDF 읽기 도구<br/>read_pdf · 쪽 번호가 붙은 텍스트"]
    AG -- "도구 호출" --> T3["filesystem MCP<br/>list_directory · read_text_file<br/>강의 폴더 하나만 · 읽기·쓰기 · 삭제 없음"]
    AG -- "도구 호출" --> T4["강의 도구<br/>note_section · merge_notes · save_questions<br/>구간 노트 → 합치기 → 문제 저장"]

    T1 -- "전사문(시각 포함)" --> AG
    T2 -- "쪽별 텍스트" --> AG
    T3 -- "파일 목록·내용" --> AG
    T4 -- "구간 노트·저장 결과" --> AG

    AG -.->|"지금 쓰는 도구"| PR["② 진행 화면"]
    AG -- "끝" --> VW["③ 노트·문제 보기 화면"]

    T4 --> FS[("문서\LectureNoteAgent\강의 이름\<br/>전사.txt · 노트_모델.md · 문제_모델.json")]
    T1 --> FS
    FS --> VW
```

처리 흐름도: [docs/flow.md](docs/flow.md) · 설계 문서: [docs/design.md](docs/design.md)

<br>


## 🔥 주요 기능 (Key Features)

- **넣기**: 녹음 파일과 강의 PDF를 고르거나 창에 끌어다 놓는다. PDF는 없어도 된다.
- **받아쓰기**: 내 PC GPU · 내 PC CPU · 인터넷(Groq) 중에서 고른다.
- **PDF 대조**: 노트의 쪽수를 누르면 그 PDF 쪽이 옆에 뜬다.
- **강의 노트**: 한눈에 요약 · 개념 정리 · 교수님 강조 · 시간순 흐름. 브라우저로 읽고 인쇄하는 html도 함께 만든다.
- **예상 문제와 채점**: 예상 문제 10개 이하와 정답·채점 기준·근거 쪽을 만들고, 답을 쓰면 채점한다.
- **모델 세 가지**: Claude Haiku 5.5 · Groq · Ollama Qwen 중 하나를 고른다.
- **폴더 하나만**: 에이전트가 읽고 쓸 수 있는 곳은 강의 폴더 하나다. API 키가 든 설정 파일은 읽을 수 없다.

<br>


## 🛠 사용 기술 (Tech Stack)

| 분야 | 기술 |
|---|---|
| 언어 | Python |
| LLM (설정에서 하나) | Claude Haiku 5.5 · Groq · Ollama Qwen |
| 받아쓰기 | 로컬 Whisper(faster-whisper) · Groq Whisper API |
| PDF 읽기 | pypdfium2 |
| MCP | `@modelcontextprotocol/server-filesystem` + Python `mcp` SDK |
| 화면 | pywebview |
| 설치 | PyInstaller · Inno Setup |

<br>


## ⚙️ 실행 방법 (Getting Started)

### 1. 설치 파일로 설치해서 쓰기

1. [Releases](https://github.com/duridrui/LectureNoteAgent/releases/latest)에서 `LectureNoteAgent-Setup-0.1.0.exe`(약 107MB)를 받는다.
2. 받은 파일을 실행해 마법사를 따라간다. `%LOCALAPPDATA%\Programs\LectureNoteAgent`에 설치되고(관리자 권한 필요 없음, 약 400MB) 시작 메뉴에 **LectureNote Agent**가 생긴다.
3. 시작 메뉴에서 **LectureNote Agent**를 연다.

- 설치한 PC에는 Python도 Node.js도 필요 없다. 설치 파일 안에 함께 들어 있다.
- 설치 파일에 코드 서명이 없어 윈도우가 경고를 띄울 수 있다.
- 제거는 윈도우 설정의 앱 목록에서 한다. 만든 노트(저장 위치의 강의 폴더, 처음 값 `문서\LectureNoteAgent`)와 설정(`%APPDATA%\LectureNoteAgent\settings.json`)은 지우지 않고 남긴다.

### 2. 소스에서 바로 실행하기
<details>
<summary>🔽 소스에서 실행하는 방법 펼치기</summary>

<br>

```powershell
git clone https://github.com/duridrui/LectureNoteAgent.git
cd LectureNoteAgent
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[local-whisper,dev]"
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m lecture_note_agent.app
```

- 필요한 것: Python 3.12, 그리고 파일 도구(filesystem MCP 서버)를 띄울 **Node.js 24 이상**. `npx`가 PATH에 있으면 앱이 서버(2.4.1)를 받아 띄운다. 처음 한 번은 내려받느라 몇 초 더 걸린다.
- Node.js를 설치하지 않고 쓰려면 Node.js와 서버가 든 폴더를 환경 변수 `LNA_NODE_DIR`로 알려 준다(`installer\build.ps1`이 만드는 `installer\build\node`가 그런 폴더다).
- `".[local-whisper,dev]"`에서 `local-whisper`는 PC에서 받아쓰는 Whisper, `dev`는 시험(pytest)이다. 받아쓰기를 Groq로만 할 거면 `local-whisper`는 빼도 된다.
- 화면 없이 한 편을 돌려 볼 수도 있다.

```powershell
.venv\Scripts\python -m lecture_note_agent.cli run --title 강의_01 --audio 녹음.m4a --pdf 강의.pdf --model claude
```

</details>

### 3. 설치 파일을 직접 만들기
<details>
<summary>🔽 설치 파일 빌드 방법 펼치기</summary>

<br>

```powershell
git clone https://github.com/duridrui/LectureNoteAgent.git
cd LectureNoteAgent
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[local-whisper]" pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build.ps1 -Python .venv\Scripts\python.exe
```

- 필요한 것: Python 3.12, [Inno Setup 6](https://jrsoftware.org/isinfo.php), 인터넷(Node.js와 MCP 서버를 받는다).
- 약 2분 뒤 `installer\Output\LectureNoteAgent-Setup-0.1.0.exe`(약 107MB)가 생긴다.

</details>

<br>


## 🔑 모델과 키 (Models & Keys)

넣기 화면에서 노트를 만들 모델 하나와 받아쓰기 방식을 고른다. 키는 화면 오른쪽 위 **설정**에 넣는다.

| 모델 | 준비할 것 |
|---|---|
| Claude Haiku 5.5 (유료) | Anthropic API 키를 설정에 넣는다 |
| Groq (무료 한도) | Groq API 키를 설정에 넣는다. 같은 키로 받아쓰기(Groq Whisper)도 쓴다 |
| Ollama Qwen (PC 로컬) | [Ollama](https://ollama.com)를 설치한다. 켜기와 모델(`qwen3:8b`, 약 5.2GB) 받기는 설정 화면의 '로컬 모델' 칸에서 한다. 키는 필요 없다 |

- 키는 `%APPDATA%\LectureNoteAgent\settings.json`에만 저장된다. 강의 폴더와 다른 곳이고, 에이전트는 이 파일을 읽을 수 없다.

<details>
<summary>🔽 키·Ollama·받아쓰기 세부 안내 펼치기</summary>

<br>

- 설정이 비어 있으면 환경 변수 `ANTHROPIC_API_KEY`·`GROQ_API_KEY`를 읽는다. 명령줄에서는 `python -m lecture_note_agent.cli set-key claude`로 넣는다(입력이 화면에 보이지 않는다).
- Ollama는 문맥 길이가 기본값(4096)이면 긴 입력의 앞부분이 잘린다. 앱의 [켜기]는 `OLLAMA_CONTEXT_LENGTH=32768`을 주고 켠다. 직접 켤 때도 이 환경 변수를 준다.
- 받아쓰기 '내 PC에서 (Whisper)'는 처음 쓸 때 모델(`large-v3-turbo`)을 인터넷으로 내려받는다. NVIDIA GPU가 있으면 **GPU로**, 없으면 CPU로 받아쓴다. 진행 화면의 '진행' 줄에 어느 쪽인지 보인다.
- GPU에 필요한 CUDA 라이브러리(cuBLAS·cuDNN)는 설치 파일에 넣지 않았다. GPU가 있는 PC에서는 넣기 화면의 [라이브러리 받기](또는 설정의 '받아쓰기 GPU 가속')로 앱이 NVIDIA 배포처에서 받아(약 1.2GB, 풀면 약 1.7GB) `%LOCALAPPDATA%\LectureNoteAgent\cuda\`에 두고 다음부터 그대로 쓴다. 받지 못하면 CPU로 받아쓴다.
- 2시간 22분짜리 녹음이 GPU(RTX 4090)로 약 2분 15초(처음 한 번 라이브러리 받기는 따로 1분 남짓), CPU로 약 34분 걸렸다. GPU가 없는 PC에서 빨리 하려면 받아쓰기를 '인터넷으로 (Groq)'로 고른다.

</details>

<br>


## 📥 넣는 것과 나오는 것 (Input & Output)

1. **넣기**: 녹음 파일(m4a·mp3·wav 등)과 강의 PDF를 고르거나 창에 끌어다 놓는다(PDF는 없어도 된다). 강의 이름을 적고, 모델과 받아쓰기(내 PC GPU · 내 PC CPU · 인터넷)를 고른 뒤 [노트 만들기].
2. **진행**: 에이전트가 지금 쓰는 도구와 쓴 순서, 받아쓰기가 GPU인지 CPU인지가 보인다. 같은 이름의 노트가 이미 있으면 덮어쓸지 먼저 묻는다.
3. **노트·문제**: 노트를 읽고, 쪽수를 누르면 그 PDF 쪽이 옆에 뜬다. 예상 문제에 답을 쓰면 채점한다.

결과는 `<저장 위치>\<강의 이름>\`에 생긴다. 저장 위치는 처음에 `문서\LectureNoteAgent`이고 넣기 화면에서 바꿀 수 있다. 같은 이름 폴더가 이미 있으면 덮어쓰지 않고 `강의_01 (2)`처럼 새 폴더를 만든다. 에이전트가 읽고 쓸 수 있는 곳은 이 폴더 하나다.

| 파일 | 내용 |
|---|---|
| `전사.txt` | 시각이 붙은 받아쓰기. 같은 강의를 다른 모델로 다시 돌릴 때 녹음을 넣지 않고 같은 강의 이름을 적으면 이 파일을 써서 다시 받아쓰지 않는다 |
| `노트_<모델>.md` | 한눈에 요약 · 개념 정리(PDF 쪽수, 받아쓰기 시각) · 교수님 강조 · 시간순 흐름 |
| `노트_<모델>.html` | 같은 노트를 브라우저로 읽고 인쇄하는 한 장. [html로 열기]로 연다 |
| `문제_<모델>.json` | 예상 문제 10개 이하와 정답·채점 기준·근거 쪽 |

녹음 원본과 PDF 원본은 읽기만 하고 옮기거나 고치지 않는다.

<br>


## 📊 실행 결과 (Results)

**시연 영상(5분 35초)**: [LectureNoteAgent-demo-0.1.0.mp4](https://github.com/duridrui/LectureNoteAgent/releases/download/v0.1.0/LectureNoteAgent-demo-0.1.0.mp4) — 설치부터 노트·예상 문제·채점까지 앱을 쓰는 모습이다. 아래 그림을 눌러도 열린다.

[<img src="docs/img/demo_poster.png" width="640" alt="시연 영상">](https://github.com/duridrui/LectureNoteAgent/releases/download/v0.1.0/LectureNoteAgent-demo-0.1.0.mp4)

같은 강의 한 편(2시간 22분 녹음 + PDF 54쪽)을 윈도우 PC에서 돌린 결과다. 표와 화면은 [results/README.md](results/README.md)에 있다.

- **녹음부터 끝까지**(Claude Haiku 5.5, 받아쓰기 CPU): 38분 28초. 그중 받아쓰기가 약 34분, 노트와 문제를 만드는 데 4분 남짓. 받아쓰기 1,517줄을 14구간으로 나눠 도구를 24번 쓰고 노트 26,061자와 예상 문제 10개를 만들었다.
- **모델 비교**(미리 만든 자막 파일을 옮긴 같은 전사문으로):

| | Claude Haiku 5.5 | Ollama Qwen `qwen3:8b` | Groq |
|---|---|---|---|
| 걸린 시간 | 245초 | 969초 | 실행하지 않음 (API 키 없음) |
| 노트 길이 | 27,849자 | 4,953자 | — |
| 예상 문제 | 10개 | 10개 | — |

![녹음부터 만든 노트](results/real_claude_note.png)

<br>


## 🎨 화면 시안 (Mockups)

구현 전에 만든 화면 시안이다. 그림이나 '시안 열기'를 누르면 브라우저에서 시안이 그대로 열린다.

| 화면 시안 | 넣기·설정 화면 시안 |
|:---:|:---:|
| [<img src="docs/img/mockup_screens.png" width="420" alt="화면 시안">](https://duridrui.github.io/LectureNoteAgent/mockup/LectureNoteAgent_%ED%99%94%EB%A9%B4_%EC%8B%9C%EC%95%88.html) | [<img src="docs/img/mockup_input_settings.png" width="420" alt="넣기·설정 화면 시안">](https://duridrui.github.io/LectureNoteAgent/mockup/LectureNoteAgent_%ED%99%94%EB%A9%B4_%EC%8B%9C%EC%95%88_%EB%84%A3%EA%B8%B0%EC%84%A4%EC%A0%95.html) |
| 넣기 · 진행 · 노트·문제 세 화면과 설정<br>[**시안 열기**](https://duridrui.github.io/LectureNoteAgent/mockup/LectureNoteAgent_%ED%99%94%EB%A9%B4_%EC%8B%9C%EC%95%88.html) | 끌어다 놓기, 저장 위치, 받아쓰기 고르기, 로컬 모델 준비<br>[**시안 열기**](https://duridrui.github.io/LectureNoteAgent/mockup/LectureNoteAgent_%ED%99%94%EB%A9%B4_%EC%8B%9C%EC%95%88_%EB%84%A3%EA%B8%B0%EC%84%A4%EC%A0%95.html) |

시안 파일은 [docs/mockup](docs/mockup)에 있다.

<br>


## ⚠️ 알려진 한계 (Limitations)

- **받아쓰기가 없는 말을 적을 때가 있다.** 조용한 구간(시작 직후, 쉬는 시간)에서 Whisper가 '감사합니다' 같은 짧은 문장을 지어낸다. 위 실행에서는 1,517줄 중 24줄이었다. 이 줄을 걸러내는 장치는 없다.
- **글자가 없는 PDF 쪽은 대조하지 못한다.** 그림으로만 된 쪽(스캔본)은 읽을 글자가 없어 쪽수를 붙이지 못한다(OCR은 하지 않는다). 위 PDF는 54쪽 중 9쪽에만 글자가 있어, 노트의 절반 넘는 문장에 '녹음만 근거' 표시가 붙었다.
- **쪽수 표시는 참고용이다.** 글자가 없는 쪽이 많은 PDF에서는 쪽수가 글자 있는 쪽, 그중에서도 낱말이 많이 겹치는 단원 구분 쪽으로 몰린다. 위 실행의 노트에서 쪽수가 붙은 37줄을 그 시각의 슬라이드 쪽(시각과 쪽을 맞춘 표 기준)과 맞춰 보니, 같은 쪽이 3줄, 한 쪽 차이가 5줄, 다른 쪽이 29줄이었다.
- **Groq 길은 실제 호출로 확인하지 못했다.** Groq 모델과 Groq 받아쓰기(큰 녹음을 조각으로 잘라 보내기)는 자동 시험으로만 확인했다.
- **작은 모델은 노트가 짧고 용어를 틀린다.** 로컬 Qwen은 받아쓰기가 잘못 알아들은 용어를 그대로 옮기는 일이 많았다.
- **설치 파일에 코드 서명이 없다.** 내려받은 설치 파일을 실행하면 윈도우가 경고를 띄울 수 있다.
- 윈도우 11 한 대에서만 확인했다.

<br>


## 💻 개발 방법 (How It Was Built)

- AI 코딩 도구 Claude Code(Anthropic)로 만든다. Claude Code 에이전트 여러 개에 화면 시안·설계와 구현·코드 리뷰 역할을 나눠 맡기고,
  나는 아래 항목을 정한 뒤 결과를 검토해 고칠 것을 지시한다.
- 구현에 들어가기 전에 내가 정한 것
  - 풀 불편: 강의 녹음을 듣고 정리하는 데 시간이 많이 들고, 녹음만으로 만든 노트는 틀린다.
  - 방식과 도구: LLM이 도구를 골라 쓰는 에이전트로 하되 도구는 적게 둔다(받아쓰기 · PDF 읽기 · filesystem MCP).
  - 입력과 출력: 입력은 이미 있는 녹음 파일만 받는다(앱에서 녹음하지 않는다). 출력은 강의 노트, 예상 문제와 채점, 강의 PDF 쪽수 대조까지로 한다.
  - 권한: 에이전트가 읽고 쓰는 곳은 강의 폴더 하나로 하고 삭제는 막는다.
  - 모델과 화면: 모델 세 가지 가운데 하나를 골라 쓰고, 같은 강의로 만든 노트를 비교해 실행 결과에 싣는다. 화면은 넣기 · 진행 · 노트·문제 셋이고, 진행 화면에 에이전트가 지금 쓰는 도구를 보인다.
  - 형태: 윈도우에 설치해 쓰는 데스크톱 앱.
- 에이전트에 맡긴 기술 선택: 화면을 pywebview로 그리기, 긴 전사문을 구간으로 나눠 쓰고 합치기, 설치 파일에 Node.js를 함께 넣기([설계 문서](docs/design.md) 5절).
- 순서: 처리 흐름도 → 화면 시안·설계 문서 → 기능 단위 구현 → 자동 시험(pytest) → 리뷰 에이전트가 코드와 문서를 검사 → 지적 반영.
- 기능 커밋 본문 첫 줄에 그 커밋이 구현한 설계 문서 2절 항목 번호를 적어, 커밋 기록을 설계 문서와 맞춰 볼 수 있게 한다.

<br>


## 📚 출처 (Credits)

- AI 도구: Claude Code(Anthropic) — 쓰는 방법은 위 '개발 방법' 절 참고.
- 시연 영상의 배경 음악과 효과음: 다른 사람의 음원을 쓰지 않고 이 프로젝트에서 파이썬 스크립트로 직접 합성했다(사인파·잡음으로 만든 소리, CC0).

<details>
<summary>🔽 앱이 쓰는 라이브러리와 라이선스 펼치기</summary>

<br>

앱이 쓰는 것(판은 확인한 실행 환경 기준)

| 이름 | 쓰는 곳 | 라이선스 |
|---|---|---|
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) 2.15 | Claude 호출 | Apache-2.0 |
| [openai](https://github.com/openai/openai-python) 3.60 | Groq·Ollama 호출(OpenAI 호환 API) | Apache-2.0 |
| [mcp](https://github.com/modelcontextprotocol/python-sdk) 2.3 | MCP 서버 연결 | MIT |
| [@modelcontextprotocol/server-filesystem](https://github.com/modelcontextprotocol/servers) 2.4.1 | 파일 도구(MCP 서버) | MIT·Apache-2.0 ([저장소 LICENSE](https://github.com/modelcontextprotocol/servers/blob/main/LICENSE) — MIT에서 Apache-2.0으로 옮겨 가는 중) |
| [Node.js](https://nodejs.org) 24 | MCP 서버 실행(설치 파일에 함께 넣음) | MIT와 그 안에 든 구성 요소의 라이선스(동봉한 LICENSE) |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 1.2 · [CTranslate2](https://github.com/OpenNMT/CTranslate2) 4.9 | 로컬 받아쓰기 | MIT |
| NVIDIA [cuBLAS](https://developer.nvidia.com/cublas) 12.9 · [cuDNN](https://developer.nvidia.com/cudnn) 9.10 | 로컬 받아쓰기를 GPU로(설치 파일에 넣지 않고 앱이 NVIDIA 배포처에서 받음) | NVIDIA 소프트웨어 라이선스(받은 폴더의 LICENSE 파일) |
| [PyAV](https://github.com/PyAV-Org/PyAV) 19 (FFmpeg 포함) | 녹음 풀기·자르기 | BSD-3-Clause (함께 든 FFmpeg는 libx264·libx265를 포함한 GPL 빌드) |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) 5.15 (PDFium 포함) | PDF 글자 읽기·쪽 그림 | BSD-3-Clause 또는 Apache-2.0 |
| [pywebview](https://github.com/r0x0r/pywebview) 6.2 | 화면 창 | BSD-3-Clause |
| [PyInstaller](https://pyinstaller.org) · [Inno Setup](https://jrsoftware.org/isinfo.php) 6 | 설치 파일 만들기 | GPL-2.0-or-later(묶은 앱에는 예외 적용) · Inno Setup License |
| [pytest](https://pytest.org) | 자동 시험 | MIT |

</details>

<details>
<summary>🔽 모델 펼치기</summary>

<br>

| 이름 | 쓰는 곳 | 비고 |
|---|---|---|
| Claude Haiku 5.5 (Anthropic) | 노트·문제·채점 | 유료 API |
| `openai/gpt-oss-120b` · `whisper-large-v3-turbo` (Groq 제공) | 노트·문제·채점 · 받아쓰기 | Groq API. 모델 자체는 Apache-2.0 · MIT |
| Qwen3 8B (`qwen3:8b`, [Ollama](https://ollama.com)로 실행) | 노트·문제·채점 | PC 로컬. Apache-2.0 |
| Whisper `large-v3-turbo` (OpenAI, faster-whisper용 변환본 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`) | 로컬 받아쓰기 | 처음 쓸 때 내려받음. 원본 모델은 MIT |

</details>

- MCP 서버의 하위 의존성과 판은 `installer/mcp-server/package-lock.json`에 있다.
- 음원·그림 등 다른 사람의 자료는 저장소에 넣지 않았다. 앱 아이콘(`installer/app.svg`)은 이 프로젝트에서 만든 것이다.

<br>


## 📄 라이선스 (License)

- 이 저장소의 코드는 **GPL-3.0-or-later**로 배포한다. 전문은 [LICENSE](LICENSE)에 있다.
- 설치 파일에는 FFmpeg(libx264·libx265 포함)가 함께 들어 있어 설치 파일도 GPL-3.0-or-later 조건으로 배포한다. 함께 든 구성 요소의 고지와 소스 받는 곳은 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)에 있고, FFmpeg·x264·x265 소스 묶음은 [Releases](https://github.com/duridrui/LectureNoteAgent/releases/latest)에 설치 파일과 함께 올려 둔다.
