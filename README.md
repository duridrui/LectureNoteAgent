# 강의 노트 에이전트 (LectureNote Agent)

강의 녹음과 강의 PDF를 넣으면, LLM 에이전트가 필요한 도구를 골라 쓰며
**강의 노트(요약·개념·교수님 강조, PDF 쪽수 대조)와 예상 문제·채점 기준**을 만들어 주는 윈도우 데스크톱 앱.

## 프로젝트 소개

- **불편**: 강의 녹음을 다시 듣고 정리하는 데 시간이 많이 들고, 녹음만으로 만든 노트는 틀린다.
- **해결**: 녹음(교수님이 말한 것)과 강의 PDF(슬라이드에 쓰인 것)를 에이전트가 대조해 노트와 예상 문제를 만든다.
- **방식**: Agent — LLM이 상황을 보고 받아쓰기 · PDF 읽기 · filesystem MCP 중 무엇을 쓸지 고른다.

처리 흐름도: [docs/flow.md](docs/flow.md) · 설계 문서: [docs/design.md](docs/design.md)

## 사용 기술

| 분야 | 기술 |
|---|---|
| 언어 | Python |
| LLM (설정에서 하나) | Claude Haiku 5.5 · Groq · Ollama Qwen |
| 받아쓰기 | 로컬 Whisper(faster-whisper) · Groq Whisper API |
| PDF 읽기 | pypdfium2 |
| MCP | `@modelcontextprotocol/server-filesystem` + Python `mcp` SDK |
| 화면 | pywebview |
| 설치 | PyInstaller · Inno Setup |

## 실행 방법

(구현 뒤 작성 — 설치 파일로 설치하는 방법과 소스에서 실행하는 방법)

## 실행 결과

(구현 뒤 `results/` 에 실행 결과를 둔다)

## 개발 방법

- AI 코딩 도구 Claude Code(Anthropic)로 만든다. Claude Code 에이전트 여러 개에 화면 시안·설계와 구현·코드 리뷰 역할을 나눠 맡기고,
  나는 무엇을 만들지 정하고 결과를 검토해 고칠 것을 지시한다.
- 순서: 처리 흐름도 → 화면 시안·설계 문서 → 기능 단위 구현 → 자동 시험(pytest) → 리뷰 에이전트가 코드와 문서를 검사 → 지적 반영.
- 기능 커밋 본문 첫 줄에 그 커밋이 구현한 설계 문서 2절 항목 번호를 적어, 커밋 기록을 설계 문서와 맞춰 볼 수 있게 한다.

## 출처

- AI 도구: Claude Code(Anthropic) — 쓰는 방법은 위 '개발 방법' 절 참고.
- 외부 라이브러리·서버·음원 출처는 쓰는 대로 여기에 적는다.
