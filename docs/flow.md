# 처리 흐름도

강의 노트 에이전트는 정해진 순서대로 도는 Workflow가 아니다. **LLM이 지금 상황을 보고 다음에 쓸 도구를 고르는 Agent 방식**이다.
앱은 쓸 수 있는 도구와 그 범위만 정하고, 어떤 순서로 몇 번 쓸지는 LLM이 정한다.
지시문에 적은 순서는 권장 순서이고, 도구가 실패하거나 결과가 빠졌을 때 무엇을 다시 할지도 LLM이 정한다.
도구는 녹음·PDF·파일에 닿는 도구 셋과 노트를 나눠 쓰는 강의 도구 셋이며, 입력에 따라 LLM에게 6~8개가 보인다([design.md](design.md) 3절).

## 1. 전체 구성

<img src="img/flow_overview.png" width="760" alt="전체 구성 흐름도">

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

## 2. 한 번 돌 때의 예 (LLM이 도구를 고르는 모습)

<img src="img/flow_example.png" width="760" alt="한 번 돌 때의 예">

```mermaid
sequenceDiagram
    actor 사용자
    participant 앱 as 앱(에이전트 루프)
    participant LLM
    participant 받아쓰기
    participant PDF as PDF 읽기
    participant MCP as filesystem MCP
    participant 강의 as 강의 도구

    사용자->>앱: 녹음·PDF·강의 이름 넣고 시작
    앱->>LLM: 목표 + 쓸 수 있는 도구 목록
    LLM->>MCP: list_directory(강의 폴더)
    MCP-->>LLM: 전사.txt 없음
    LLM->>받아쓰기: transcribe_audio()
    받아쓰기-->>LLM: 10분 구간 목록 (전사.txt 저장)
    LLM->>PDF: read_pdf(쪽 목록)
    PDF-->>LLM: 쪽별 텍스트
    loop 구간마다
        LLM->>강의: note_section(구간 번호)
        강의-->>LLM: 맞는 PDF 쪽과 대조한 구간 노트
    end
    LLM->>강의: merge_notes()
    강의-->>LLM: 노트_<모델>.md·노트_<모델>.html 저장
    LLM->>MCP: read_text_file(노트_<모델>.md)
    Note over LLM: 노트에서 예상 문제·정답·채점 기준을 만든다
    LLM->>강의: save_questions(문제 목록)
    강의-->>LLM: 문제_<모델>.json 저장
    LLM-->>앱: 끝
    앱-->>사용자: 노트·문제 보기 화면
```

같은 강의를 다시 돌리면 LLM은 폴더에 `전사.txt`가 이미 있는 것을 보고 받아쓰기 대신 `transcript_sections`로 구간 목록만 얻는다.
PDF를 넣지 않았거나 글자가 없는 스캔본이면 PDF 읽기 도구가 보이지 않고, 노트에 쪽수를 붙이지 않는다.
이렇게 상황에 따라 쓰는 도구가 달라지는 것이 Agent 방식이다.

## 3. 앱이 지키는 선 (LLM이 넘을 수 없는 것)

| 선 | 지키는 곳 |
|---|---|
| 파일은 고른 강의 폴더 안에서만 읽고 쓴다 | filesystem MCP 서버를 그 폴더 하나로만 띄운다 |
| 삭제·이동은 못 한다 | 앱이 MCP 서버 도구 중 보기·읽기·쓰기·폴더 만들기 네 개만 부른다 |
| 있는 파일을 덮어쓰기 전에는 사용자에게 묻는다 | 앱이 `write_file` 호출을 가로채 확인 창을 띄운다 |
| 무한히 돌지 않는다 | 도구 호출 횟수 상한, 넘으면 멈추고 알린다 |
| API 키는 저장소·로그에 남지 않는다 | 키는 사용자 PC의 앱 설정에 두고, 비어 있으면 환경 변수에서 읽되 파일로 옮겨 쓰지 않는다 |

자세한 근거와 예외 상황은 [design.md](design.md)에 있다.
