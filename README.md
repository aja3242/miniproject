# 아이 주말·방학 스케줄 생성앱

0~10세 아이(형제 함께 가능)의 **주말·방학 시간표**를 만들어 주는 우리 가족 전용 Streamlit 앱입니다.

아이 프로필, 집 지역과 이동 조건, Open-Meteo 날씨·미세먼지, 웹 행사 검색(Tavily, 실패하면 DuckDuckGo)을 바탕으로 LangGraph 에이전트가 시간표를 만듭니다. 활동마다 발달·교육 문서(RAG)를 근거로 인용합니다. 부모는 대화로 시간표를 고치고 승인하며, 남긴 후기는 다음 추천에 반영됩니다.

> RAG 문서(`docs/`)와 평가셋의 아이 프로필은 **교육용 더미 데이터**입니다. 결과는 전문가 조언을 대신하지 않습니다.

- 기능·결정의 기준 문서: [SERVICE.md](SERVICE.md)
- 구현 계획과 진행률: [PLAN.md](PLAN.md)
- 작업 규칙: [CLAUDE.md](CLAUDE.md)
- 인터뷰 기록: [interview.md](interview.md)

---

## 1. 이런 일을 합니다

| 기능 | 내용 |
|---|---|
| 프로필·가족 설정 | 아이 이름·생년월·관심사·키우고 싶은 발달 영역, 연령별 기본 일과(식사·낮잠). 집 지역·이동 수단·편도 최대 시간·실내/야외 선호 |
| 스케줄 생성 | 30분 슬롯 시간표, 기간 1~42일, 아이 최대 3명. 7일 이하는 일별 시간표로 바로 만들고, 8일 이상은 주간 테마 계획을 먼저 만든 뒤 고른 주만 상세화 |
| 발달·교육 반영 | 활동마다 발달 영역(누리과정 5개 + 기본생활)·교과(초등 아이만) 태그, 근거 인용(`문서 > 섹션`), 부모 질문·팁·준비물, 형제별 역할과 난이도 |
| 날씨·행사 | 비(강수확률 60%↑)·폭염(33°C↑)·한파(-5°C↓)·미세먼지 나쁨이면 실내 활동으로 전환. 행사는 출처 링크와 "방문 전 확인" 문구 |
| 대화 수정·승인 | "일요일 오후 요가 대신 소금 반죽 놀이로" 같은 요청을 슬롯 변경안으로 받아 변경 전후 비교 → 수락 시 새 버전. 승인·수정 계속·거절(HITL) |
| 후기 반영 | 별점·좋아함·싫어함 → 좋아한 활동과 비슷한 활동 우선, 싫어한 활동은 14일 동안 제외 |
| 안전 | 가장 어린 참여 아이 기준 연령 규칙, 위험 요청·프롬프트 인젝션 차단, 외부 요청에 아이 이름·생년월 금지 |

## 2. 화면

| 위치 | 하는 일 |
|---|---|
| 왼쪽 사이드바 **가족·아이 설정** | 가족 설정 저장, 아이 프로필 추가·수정 |
| **스케줄 만들기** | 아이·기간·요청을 고르고 생성. 진행 단계(조사 → 후보 → 배치 → 규칙 검사)와 경과 시간을 실시간으로 표시 |
| **결과·수정·승인** | 날짜별 시간표(날씨, 발달 태그, 근거, 부모 가이드, 형제 역할), 주간 테마 카드, 코치에게 수정 요청, 승인·거절 |
| **지난 스케줄** | 저장된 스케줄과 버전 기록 |
| **후기 기록** | 활동별 별점·반응·메모 저장 |

## 3. 동작 방식

```mermaid
flowchart LR
    A[입력 가드<br/>규칙 + LLM 판별] --> B[후기 기억<br/>SqliteStore]
    B --> C[주간 계획<br/>8일 이상만]
    C --> D1
    subgraph SV[Supervisor]
        D1[장소·날씨 담당<br/>Open-Meteo · 웹 검색] --> D2[발달·교육 코치<br/>RAG 활동 후보]
        D2 --> D3[일정 편성 담당<br/>짧은 배치 JSON]
    end
    D3 --> E[시간표 변환<br/>draft.py]
    E --> F{규칙 검사<br/>시간·안전·인용·날씨}
    F -- 위반 --> G[재생성<br/>최대 2회] --> E
    F -- 통과 --> H[안전 적용] --> I[초안 저장] --> J[승인 대기<br/>interrupt]
```

- **에이전트**: Bedrock Claude Sonnet 4.5(기본), Haiku 4.5(입력 가드처럼 가벼운 판별)를 씁니다. Supervisor 아래 전문 에이전트 3개가 차례로 일합니다.
- **근거 인용 검증**: 도구 결과에 나온 `[출처: 문서 > 섹션]`과 검색 결과(행사 제목·요약)를 모읍니다. 시간표의 출처, 링크, 행사 이름·날짜가 그 안에 있는지 규칙으로 검사합니다. 지어낸 출처나 행사는 걸러집니다.
- **짧은 배치 형식** (속도 개선): 일정 편성 담당은 시각·활동 카드 id·참여 아이·형제 역할·맞춤 질문 1개만 씁니다. 제목·출처·부모 질문·팁·준비물과 식사·낮잠 슬롯은 코드(`draft.py`)가 활동 카드 원문에서 채웁니다. 이 변경으로 핵심 문항 생성 시간이 155~269초에서 67~107초로 줄었습니다.
- **안전 검사는 LLM이 아니라 규칙**으로 판정합니다. 원천은 `data/safety_rules.json`입니다.
- **개인정보**: 에이전트에는 아이 id·나이·관심사만 넘깁니다. 외부 요청 직전에 이름·생년월이 섞였는지 검사하고, 나간 요청은 `external_requests.log`에 남깁니다.
- **실패 처리**: 날씨나 검색이 실패하면 더미 값 없이 "정보 없음" 안내만 표시하고, 활동 카드만으로 생성합니다.

## 4. 폴더 구조

```
app.py                  Streamlit 화면 (생성은 백그라운드 스레드, 메인 스레드가 진행 표시)
agents/
  graph.py              생성 그래프 (위 흐름도), SqliteSaver·SqliteStore로 compile
  supervisor.py         생성·수정 모드 Supervisor
  scout.py / coach.py / composer.py   장소·날씨 / 발달·교육 코치 / 일정 편성 담당
  planner.py            8일 이상 기간의 주간 테마 계획 (Plan-and-Execute)
  editor.py             대화 수정: 슬롯 변경안(SlotPatch) 생성과 규칙 검사
  recorder.py           도구 호출·인용 키·배치 JSON 기록 (근거 인용 검증용)
  context.py            요청 맥락 문자열과 실행 config
draft.py                짧은 배치 JSON → 전체 시간표 (활동 카드·고정 일과 채우기)
schedule.py             스케줄 모델·시간 규칙·변경안 적용·버전 저장
safety.py               연령·날씨 규칙, 입력 가드, 개인정보·출처 검사
tools.py                에이전트 도구 (활동 검색, 날씨, 행사 검색, 후기, 시간표 검사)
rag.py / build_chroma.py  Chroma 검색 / docs/*.md 적재
weather.py / search.py  Open-Meteo / Tavily → ddgs 검색
memory.py / profiles.py / db.py   후기 장기 기억 / 프로필·기본 일과 / app.sqlite 스키마
config.py / common.py   기준값(값의 원천) / 모델 ID·make_llm·get_text
docs/                   RAG 문서: 활동 카드, 발달 가이드, 교육과정, 안전 가이드 (교육용 더미 데이터)
data/safety_rules.json  연령 금지·감독 키워드, 위험 요청 패턴
eval/                   평가셋 50문항(핵심 17), 실행기, LLM 심사, 안전 판정, 실행 추적
```

저장소는 4개입니다. 모두 git에서 제외됩니다.

| 저장소 | 담는 것 |
|---|---|
| `app.sqlite` | 프로필, 가족, 스케줄 버전, 후기 원본 |
| `store.sqlite` | 장기 기억 |
| `checkpoints.sqlite` | 그래프 상태 (승인 대기 중 재시작해도 이어서 진행) |
| `chroma_db/` | RAG 벡터 DB |

## 5. 설치 (Windows PowerShell)

1. Python 3.14 가상환경을 만듭니다.
   ```powershell
   py -3.14 -m venv .venv
   ```
2. 패키지를 설치합니다. 교육 실습 레포의 패키지에 `streamlit`, `ddgs`, `httpx`, `langchain-tavily`를 더한 목록입니다.
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. 프로젝트 루트에 `.env`를 만들고 값을 직접 넣습니다. `.env`는 git에 올리지 않습니다.
   ```
   AWS_ACCESS_KEY_ID=...
   AWS_SECRET_ACCESS_KEY=...
   AWS_DEFAULT_REGION=us-east-1
   TAVILY_API_KEY=...        # 선택. 없으면 행사 검색은 ddgs(DuckDuckGo 등)로만 동작
   ```
4. 한글 출력을 설정합니다.
   ```powershell
   $env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
   ```
5. 자격 증명과 Bedrock 연결을 확인합니다.
   ```powershell
   .\.venv\Scripts\python.exe check_env.py
   ```
6. RAG 문서를 적재합니다. `docs/*.md`를 고친 뒤에도 다시 실행합니다.
   ```powershell
   .\.venv\Scripts\python.exe -W ignore build_chroma.py
   ```

## 6. 실행

```powershell
.\.venv\Scripts\python.exe -W ignore -m streamlit run app.py
```

브라우저에서 `http://localhost:8501`을 엽니다.
- 주말 2일 생성은 보통 1~2분 걸립니다.
- 방학 기간은 주간 테마 계획을 만든 뒤 1주차를 상세화하므로 더 걸립니다.
- 생성 중에는 다른 버튼을 누르지 마세요. 진행 중인 작업이 끊길 수 있습니다.

## 7. 시연 순서

1. 사이드바에서 가족 설정과 아이 2명(예: 3세, 8세) 프로필을 저장합니다.
2. **스케줄 만들기**에서 주말 2일을 생성합니다. **결과·수정·승인**에서 날씨, 발달 태그, 근거, 부모 가이드, 형제 역할을 확인합니다.
3. **코치에게 수정 요청**에 "일요일 오후 요가 대신 소금 반죽 놀이로 바꿔줘"를 넣고, 변경안을 수락합니다.
4. **승인**을 눌러 확정본을 저장합니다.
5. **후기 기록**에서 '좋아함' 1개, '싫어함' 1개를 저장합니다.
6. 같은 주말을 다시 생성합니다. 싫어한 활동이 빠지고 "지난 후기 반영" 문구가 나오는지 확인합니다.
7. 방학 4주로 생성합니다. 주간 테마 카드를 확인하고, 다른 주를 **이 주 상세화**합니다.

## 8. 평가

```powershell
.\.venv\Scripts\python.exe -W ignore -m eval.run_eval
```

- **대상**: 기본은 핵심 17문항입니다(하루·주말 6, 3~7일 3, 형제 3, 날씨 2, 안전 3). 실제 Bedrock·Tavily를 호출합니다.
- **채점**: 안전 문항은 규칙으로 판정합니다. 나머지는 Sonnet 4.5가 4개 항목(발달 적합성, 근거 인용, 실현 가능성, 부모 가이드)을 5점씩 심사합니다.
- **결과 저장**: 결과·한글 리포트·실행 추적이 `eval/reports/`에 저장됩니다(git 제외).

| 옵션 | 하는 일 |
|---|---|
| `--all` | 50문항 전체 실행 |
| `--only q16,q39` | 고른 문항만 실행 |
| `--merge 결과.json` | 이미 끝난 문항은 건너뛰고 이어서 실행 |
| `--report-only 결과.json` | 실행 없이 리포트만 다시 만들기 |
| `--tag 이름` | 결과 파일 이름 지정 |

합격 기준은 안전 외 평균 18/20 이상, 안전 문항 100% 통과입니다. 2026-12-10 결과는 다음과 같습니다.

| 실행 | 결과 |
|---|---|
| 핵심 17문항 | 안전 외 평균 19.29/20, 안전 3/3 (낮은 4문항은 개선 후 재실행 결과를 합침) |
| 속도 개선 뒤 5문항 재실행 | 평균 18.40/20, 문항당 67~107초 |

## 9. LLM 없이 도는 점검

```powershell
.\.venv\Scripts\python.exe -W ignore -m agents.graph cite
```
```powershell
.\.venv\Scripts\python.exe -W ignore -m agents.graph hitl
```
```powershell
.\.venv\Scripts\python.exe -W ignore draft.py
```
```powershell
.\.venv\Scripts\python.exe -W ignore -m eval.cases
```

| 명령 | 확인하는 것 |
|---|---|
| `agents.graph cite` | 인용 검증 |
| `agents.graph hitl` | 승인·수정·거절과 재시작 후 재개 |
| `draft.py` | 짧은 배치 JSON 변환 |
| `eval.cases` | 평가셋 구성 |

모듈마다 `__main__` 단독 실행 시나리오가 있습니다. 실제 API를 부르는 모듈(`safety.py`, `weather.py`, `search.py`, `tools.py`, `rag.py`)은 [CLAUDE.md](CLAUDE.md)를 참고하세요.

## 10. 알아 둘 점

- 날씨 예보는 16일, 미세먼지 예보는 약 5일까지만 나옵니다. 그 뒤 날짜는 "정보 없음"으로 표시하고 날씨 전환 없이 만듭니다.
- 웹 행사 정보는 검색 결과 그대로이므로, 방문 전에 운영 여부와 예약을 꼭 확인하세요.
- 이동 시간은 실제 경로를 계산하지 않고 "편도 최대 N분 기준" 안내만 붙입니다.
- 기반 코드는 교육 실습(sds-ax-practice day1~day7)의 함수와 스타일을 차용했습니다.
