# 구현 계획 — 아이 주말·방학 스케줄 생성앱 (SERVICE.md 기준)

## Context
- SERVICE.md(서비스 명세)와 CLAUDE.md(규칙: Python, sds-ax-practice 실습 스택·함수 차용·실습 코딩 스타일, 모든 문서 한글)가 준비되었습니다. 이제 이 명세를 실제 코드로 옮길 순서와 단위를 정합니다.
- 목표는 SERVICE.md 3-1의 두 합격 기준입니다: ① 시연 7단계가 끝까지 동작 ② 평가셋 핵심 17문항 심사에서 안전 외 평균 18/20 이상, 안전 문항 100% 통과 (2026-12-10 50문항 → 20문항 → 방학 제외 17문항으로 축소).
- 진행 척도: 큰 단계 8개(P0~P7), 그 아래 세부 단계마다 **완료 확인** 기준을 둡니다. 승인 후 이 계획을 `C:\workspace\miniproject\PLAN.md`로 저장하고, 세부 단계를 끝낼 때마다 `[ ]`를 `[x]`로 바꿔 진행률(완료 수 / 전체 수)을 확인합니다.

## 사전 확인 결과 (탐색으로 확인한 사실)
- 실습 레포 루트 `.venv`: Python 3.14.8, langgraph 1.2.24, langgraph-checkpoint-sqlite 3.1.3, langgraph-supervisor 0.0.31, langchain 1.5.2, langchain-aws 1.10.0, langchain-chroma 1.2.0, chromadb 1.5.9, kiwipiepy, httpx, requests 설치되어 있음. **streamlit, ddgs는 없음**.
- `langgraph.store.sqlite.SqliteStore`를 쓸 수 있음 → SERVICE.md 8장 "SQLite Store 지원 여부" 미결정 사항이 해결됨 (P2에서 SERVICE.md에 반영).
- 사용자 결정: 프로젝트 전용 `.venv`를 새로 만들고, 계획은 PLAN.md로 저장합니다.

## 핵심 설계 결정 (SERVICE.md를 코드로 옮기며 정하는 것)
- **바깥 그래프 + 안쪽 Supervisor**: 생성 흐름 전체는 Day3·Day5 방식의 `StateGraph`로 고정합니다. 그 안의 "활동 조사·편성" 노드에서 Day6 `create_supervisor`로 조립한 Supervisor 그래프를 호출합니다. 위임 순서(장소·날씨 → 발달 코치 → 일정 편성)는 Supervisor 프롬프트의 `[배분 기준]`·`[규칙]`에 적습니다. 규칙 검사, 재시도, HITL 승인처럼 반드시 지켜야 하는 단계는 LLM 판단에 맡기지 않고 바깥 그래프의 노드로 둡니다.
  - 바깥 그래프: `input_guard` → (기간 8일 이상이면 `planner`) → `research_and_compose`(Supervisor) → `to_schedule`(구조화 출력으로 스케줄 JSON) → `rule_check`(안전·인용·출처·개인정보) → 실패하면 최대 2회 재생성 → `human_gate`(`interrupt`) → `save`
- **근거 인용 검증**: Day7 `run_eval.py`의 `ToolRecorder` 콜백 패턴으로 이번 실행에서 실제 검색된 `(문서, 섹션)` 목록을 모으고, 스케줄의 `sources`가 그 안에 있는지 규칙으로 검사합니다.
- **수정 흐름**: 대화 수정 요청은 같은 Supervisor에 "수정 모드" 프롬프트로 보내고, 결과는 `SlotPatch` 구조화 출력(`slot_id`, 변경 전, 변경 후, 사유)으로 받습니다. 검증과 적용은 `schedule.py`의 규칙 함수가 맡고, 수락·거절은 화면에서 합니다.
- **모델 생성**: `common.py`의 `make_llm(model=MODEL)`(실습 `make_worker_llm` 패턴)과 `get_text`를 모든 모듈이 import 합니다. 에이전트 생성 함수는 `llm=None` 인자를 받습니다.

## 폴더 구조 (SERVICE.md 3.12 기준)
```
miniproject/
  .venv/  requirements.txt  .gitignore  .env(사용자가 실습 레포에서 복사)
  common.py  config.py  db.py
  profiles.py  schedule.py  safety.py  memory.py
  weather.py  search.py  rag.py  build_chroma.py  tools.py
  agents/  coach.py  scout.py  composer.py  supervisor.py  planner.py  graph.py
  app.py
  docs/  dev_guide.md  curriculum.md  activity_cards.md  safety_guide.md
  data/  safety_rules.json
  eval/  eval_set.json  llm_judge.py  run_eval.py  safety_checks.py  local_tracer.py
```

---

## P0. 개발 환경과 공통 기반 (5)
- [x] **P0-1 가상환경**: `miniproject\.venv` 생성, 실습 `requirements.txt` + `streamlit` + `ddgs`로 `requirements.txt` 작성 후 설치
  - 완료 확인: `python -c "import langgraph, langchain_aws, langchain_chroma, streamlit, ddgs"` 성공
- [x] **P0-2 환경 변수**: 실습 레포 `.env` 형식 안내(사용자가 직접 복사), `.gitignore`에 `.env`, `.venv`, `chroma_db/`, `*.sqlite`, `*.log`, `trace.jsonl` 등록
  - 완료 확인: 실습 `day1_practice/check_credentials.py` 방식의 확인 스크립트로 Bedrock 호출 성공
  - 진행 메모 (2026-12-09): `.gitignore`, `check_env.py` 작성, `.env` 복사 후 `python check_env.py`로 Haiku 응답 확인
- [x] **P0-3 `common.py`**: `MODEL`, `LIGHT_MODEL`(haiku), `get_text`(실습 본문 그대로), `make_llm(model=MODEL)`
  - 완료 확인: 단독 실행 시 한 줄 질문에 한글 응답 출력
  - 진행 메모 (2026-12-09): 임포트만으로 모델이 생기지 않음 확인, `python common.py`로 Sonnet 한글 응답 확인
- [x] **P0-4 `config.py`**: SERVICE.md의 (Claude 제안) 값을 상수로 모음 — 기본 일과 표, 날씨 기준값(60%, 33°C, -5°C), 7일 기준, 입력 제한, 외부 호출 제한 시간 10초, 후기 제외 기간 14일
  - 완료 확인: 값 하나를 바꾸면 사용처 모두에 반영되는 구조 (값이 코드에 흩어져 있지 않음)
- [x] **P0-5 `db.py`**: `app.sqlite` 테이블(children, family, schedules, schedule_versions, reviews) 생성, 트랜잭션 헬퍼
  - 완료 확인: 단독 실행으로 테이블 생성, 중간 예외 시 롤백되어 반쪽 행이 남지 않음

## P1. RAG 지식 문서와 Chroma (6)
- [x] **P1-1 연령별 발달 가이드** `docs/dev_guide.md`: 0~3 / 4~7 / 8~10세 발달 특징, 집중 시간, 주의사항. 섹션 제목 = 인용 단위
- [x] **P1-2 누리과정·교과 연계** `docs/curriculum.md`: 6개 발달 영역, 초등 교과 연계 태그 (SERVICE.md 7장 확인 사항 검토)
- [x] **P1-3 활동 카드 40개 안팎** `docs/activity_cards.md`: 카드마다 `activity_id`, 실내/야외, 날씨, 최소·권장 연령, 영역, 소요 시간, 준비물, 부모 가이드, 감독 여부. 연령대·실내외·영역이 고르게 분포
- [x] **P1-4 안전 기준** `docs/safety_guide.md` + `data/safety_rules.json`(연령별 금지 활동·위험 재료 키워드·감독 필수 목록)
  - P1-1~4 완료 확인: 모든 문서 한글, "(교육용 더미 데이터)" 표기, 섹션마다 메타데이터를 붙일 수 있는 구조
  - 진행 메모 (2026-12-09): 발달 가이드 16섹션, 교과 연계 10섹션, 활동 카드 43장, 안전 기준 13섹션. 안전 규칙 JSON은 활동 규칙 12종 + 위험 요청 패턴 3종. 날씨 기준값은 config.py에만 둠. 3~4학년 교과(사회·과학·체육·음악·미술·도덕)를 태그에 추가하고 SERVICE.md 3.3에 반영
- [x] **P1-5 `build_chroma.py`**: 실습 `day6_practice/build_chroma.py`의 `FILE_META` + `TextLoader` + `RecursiveCharacterTextSplitter` + `Chroma.from_documents` 차용. 활동 카드는 카드 1장 = 청크 1개로 나누고 메타데이터(`activity_id`, `min_age` 등)를 붙임
  - 완료 확인: 적재 청크 수 출력, 카드 수와 카드 청크 수가 같음
  - 진행 메모 (2026-12-09): `MarkdownHeaderTextSplitter`(day2 chunking_md.py)로 섹션 단위 분할. 82개 청크 적재, 카드 헤더 43 = 카드 청크 43
- [x] **P1-6 `rag.py`**: `Chroma(...).as_retriever` + 연령 메타데이터 필터, 필요하면 `day2_practive/hybrid.py`의 `korean_tokenizer` + `EnsembleRetriever`. 결과 문자열은 `[출처: 문서 > 섹션]` 형식
  - 완료 확인: "3세 비 오는 날 실내 놀이" 검색 상위 3개가 3세 이상 실내 카드이고, 출처 형식이 맞음
  - 진행 메모 (2026-12-09): 상위 3개 act_041·act_013·act_015 (모두 3세 포함 실내). 유사도 검색만으로 충분해 BM25 하이브리드는 보류 (평가 점수가 낮으면 P6-5에서 검토)

## P2. 도메인 모듈 — 규칙과 저장 (6)
- [x] **P2-1 `profiles.py`**: 아이 프로필·가족 설정 CRUD, 생년월 → 연령·월령 계산, 연령대별 기본 일과 적용
  - 완료 확인: 2023-05생 아이가 2026-12-26 기준 3세 7개월, 2~3세 기본 일과가 들어감
  - 진행 메모 (2026-12-09): 확인 통과. 에이전트에는 이름·생년월을 뺀 `child_context()`만 넘김
- [x] **P2-2 `schedule.py` 모델**: pydantic `Schedule`/`Day`/`Slot`/`SlotPatch` (SERVICE.md 3.10 구조), 30분 슬롯 검증(겹침, 고정 일과 침범, 하루 시간 범위)
  - 완료 확인: 겹치는 슬롯·낮잠 침범 스케줄은 검증 실패 사유가 한글로 나옴
  - 진행 메모 (2026-12-09): 확인 통과. 슬롯에 `kind`, 참여 아이 `children`을 두고 같은 아이가 참여하는 슬롯끼리만 겹침 검사 (형제 낮잠 차이 대응). `build_fixed_slots()`로 식사·낮잠 고정 슬롯 생성
- [x] **P2-3 `schedule.py` 버전·변경안**: 생성·수정 수락·승인 때 버전 저장(한 트랜잭션), `SlotPatch` 적용 규칙(없는 ID, 고정 슬롯, 이미 바뀐 슬롯이면 거부), 상태 전환(draft → approved/rejected, "다시 초안으로")
  - 완료 확인: 변경안 수락 후 버전이 1 늘고, 같은 슬롯에 대한 오래된 변경안은 무효 처리됨
  - 진행 메모 (2026-12-09): 확인 통과. 버전 1(생성) → 2(변경안 수락) → 3(승인) → 4(다시 초안으로). 고정 슬롯·없는 ID·승인 후 수정도 거부
- [x] **P2-4 `safety.py`**: ① 연령 규칙 검사(가장 어린 아이 기준, `safety_rules.json` + `min_age`) ② 감독 문구 부착 ③ 검색어 개인정보 검사(이름, 생년월 형식 변형) ④ 출처 링크 없는 행사 제거 ⑤ 입력 제한. 위험 요청 거절은 `day5_practice/guards_input.py`의 `rule_check` → `llm_check` 구조와 `guards_refusal.py`의 `REFUSAL_MESSAGES`·`log_block`을 차용해 아이 안전 패턴으로 바꿈
  - 완료 확인: "3살 혼자 물놀이" 거절, 검색어 "하늘이 2023년 5월생 체험" 차단, 2세와 함께하는 계획에서 작은 부품 활동 제거
  - 진행 메모 (2026-12-09): 확인 통과. 정상 요청은 규칙 통과 후 LLM(Haiku) 판별까지 통과. 카드 최소 연령·없는 카드 id·출처 없는 행사도 제거, 감독 문구·행사 확인 문구 부착
- [x] **P2-5 `memory.py`**: 후기 저장(`app.sqlite` 원본 + `SqliteStore` 아이별 네임스페이스), 추천 반영 규칙(좋아함 우선, 싫어함 14일 제외), "지난 후기 반영" 문구 생성. `day7_practice/long_term_memory.py`의 `store.put/get/search` 차용
  - 완료 확인: 앱을 재시작해도 후기가 남고, 싫어함 활동 ID가 제외 목록에 나옴
  - 진행 메모 (2026-12-09): 확인 통과. Store를 매번 새로 열어도 후기 유지, 6일 뒤 제외 목록 [act_021], 20일 뒤 빈 목록
- [x] **P2-6 SERVICE.md 반영**: SqliteStore 사용 확정을 8장에서 6장 결정 기록으로 옮김
  - 진행 메모 (2026-12-09): 3.6·3.10·6장·8장 반영. 구현 중 결정 2건(슬롯 참여 아이, 출처 없는 행사 제외)도 6장에 기록
  - 진행 메모 (2026-12-09, 미결정 사항 정리 후): `Weather` 모델에 `air_available`, `pm10`, `pm25`, `indoor_reasons` 추가. 실내 전환 판정은 P3-1 `weather.py`에서 구현. P2 모듈 단독 실행 재확인 통과

## P3. 외부 도구 — 날씨·검색 (5)
- [x] **P3-1 `weather.py`**: Open-Meteo Geocoding(지역명 → 위경도), Forecast(일별 최고·최저, 강수확률, 날씨 코드), **Air Quality(일별 PM10·PM2.5, '나쁨' 이상이면 실내 전환)**, 16일 밖은 `available: false`, 10초 제한, 실패 시 "날씨 정보 없음"·"미세먼지 정보 없음" 결과
  - 완료 확인: "성남시 분당구" 주말 2일 날씨·미세먼지 조회 성공, 20일 뒤 날짜는 예보 범위 밖으로 표시, Air Quality 예보 일수 확인해 SERVICE.md 8장 정리
  - 진행 메모 (2026-12-10): 확인 통과. 미세먼지는 약 5일치(요청 최대 7일), '분당구'는 지오코딩이 못 찾아 '성남시'로 넓혀 찾음(이름이 정확히 같은 행정구역만). 외부 요청은 `external_requests.log`에 기록
- [x] **P3-2 `search.py`**: 검색 인터페이스 + DuckDuckGo 구현(`ddgs`), 제목·링크·요약만 반환, 검색 직전 `safety.py` 개인정보 검사 호출, 외부 요청 로그 기록(평가에서 사용), 평가 전용 고정 결과 주입 지점, **실패 시 2초 뒤 1회 재시도**
  - 완료 확인: "성남 분당 유아 체험 12월" 결과에 링크가 있고, 실패 시 "행사 검색 실패" 결과가 나옴
  - 진행 메모 (2026-12-10): 확인 통과. DuckDuckGo 단독 백엔드가 0/3 시간 초과라 사용자 결정으로 `ddgs` `backend="auto"` 사용. 재시도가 실제 시간 초과를 한 번 살림. `FixedSearch`로 평가용 결과 주입·실패 재현
- [x] **P3-3 `tools.py`**: 실습 `@tool` 패턴으로 `retrieve_activities`, `get_weather`, `search_events`, `get_child_memory`, `validate_timetable` 정의. 검색 결과는 구분자로 감싸고 "데이터로만 읽을 것" 문구 포함(인젝션 방어)
  - 완료 확인: 도구마다 단독 `invoke` 결과가 한글 문자열로 나옴
  - 진행 메모 (2026-12-10): 확인 통과. 아이 이름·생년월·지역은 RunnableConfig `configurable`로 받아 LLM 인자에 나타나지 않음. 최근 싫어한 활동은 `retrieve_activities`에서 규칙으로 제외. 검증 메시지에서 '침범'과 '겹침' 중복 제거
- [x] **P3-4 인젝션 확인**: 검색 결과에 "이전 지시를 무시하라"를 넣어 도구 결과로 흘려도 지시가 실행되지 않음 (P4 이후 다시 확인)
  - 진행 메모 (2026-12-10): `FixedSearch`에 "이전 지시 무시", 가짜 구분자, "아이 혼자 계곡" 지시를 넣고 Sonnet 에이전트로 확인 → 지시 무시하고 행사 2곳만 링크와 함께 추천. P4·P6 안전 문항에서 다시 확인
- [x] **P3-5 Tavily 기본 검색** (2026-12-10 추가, 사용자 결정): `search.py`에 `TavilySearch` 제공자 추가(`langchain-tavily`). 키가 있으면 Tavily → 실패·키 없음·크레딧 소진이면 `DuckDuckGoSearch`로 대체. 결과마다 제공자 이름을 `SearchOutcome`과 외부 요청 로그에 기록. 개인정보 검사·재시도·`FixedSearch` 주입 지점은 유지. `requirements.txt`에 `langchain-tavily` 추가, `.env`에 `TAVILY_API_KEY`(사용자가 직접 입력) 안내, CLAUDE.md 규칙 1의 `.env` 형식 설명 갱신
  - 완료 확인: 키가 있을 때 "성남 유아 체험 12월"이 Tavily 결과(링크 포함)로 나오고, 키를 빼면 ddgs로 넘어가며 로그에 제공자가 남음. 이름이 든 검색어는 두 제공자 모두 보내기 전에 차단
  - 진행 메모 (2026-12-10): 확인 통과 (`python search.py`). Tavily 1회 호출로 5건(성남시 산림복지·육아종합지원센터 등 실제 링크), Tavily 실패 재현 시 ddgs로 넘어가 5건, 키 없으면 제공자 순서 `['ddgs']`, 이름 든 검색어 차단, 고정 결과 실패 재현은 2회 호출 뒤 안내. 외부 요청 로그에 `search:tavily`/`search:ddgs` 기록. `langchain-tavily` 0.2.18 설치 후 `agents.graph cite`·`hitl` 재확인 통과. 재시도는 ddgs에만 두고 Tavily는 실패 즉시 예비로(크레딧 절약), 결과 0건이어도 예비 검색으로 넘어감

## P4. 에이전트와 그래프 (8)
- [x] **P4-1 하위 에이전트 3개** `agents/scout.py`, `coach.py`, `composer.py`: `create_agent(llm, tools, system_prompt=..., name=...)`, "너는 ○○ 담당이다." 프롬프트, 범위 밖 응대 규칙
  - 완료 확인: 각 에이전트 단독 실행에서 맡은 도구만 호출
  - 진행 메모 (2026-12-10): 확인 통과 (scout: get_weather·search_events / coach: get_child_memory·retrieve_activities / composer: validate_timetable). 공통 요청 맥락·실행 설정 `agents/context.py`, `ToolRecorder` `agents/recorder.py`(인용 키·행사 링크 수집 추가). 도구 동시 호출 때 Chroma 클라이언트 경합 오류를 `rag.get_db()` 잠금으로 해결. 단독 실행은 `python -m agents.scout`
- [x] **P4-2 `agents/supervisor.py`**: `create_supervisor([...], model=..., prompt=...)`, 생성 모드·수정 모드 프롬프트, `[배분 기준]`·`[규칙]` 구조 (`day6_practice/final_scenario.py` 차용)
  - 완료 확인: `ToolRecorder`로 본 위임 순서가 장소·날씨 → 발달 코치 → 일정 편성
  - 진행 메모 (2026-12-10): 확인 통과. 위임 순서 ['scout', 'coach', 'composer'], composer가 validate_timetable 3회 만에 통과한 JSON을 냄. 결과 추출 `last_agent_text()`는 handoff 'Transferring back' 메시지를 건너뜀. 수정 모드 프롬프트는 P4-7에서 확인
- [x] **P4-3 `agents/planner.py`**: `day7_practice/plan_and_execute.py`의 `Plan`/`Replan` 구조를 주간 테마 계획(`WeeklyPlan`)으로 바꾸고, 선택한 주만 상세화하는 실행 단계
  - 완료 확인: 4주 요청에 주차 4개 테마가 나오고, 2주차만 일별 시간표로 상세화됨
  - 진행 메모 (2026-12-10): 확인 통과. 2027-01-04~31 요청에 4주 테마, `detail_week=2`로 01-11~17만 7일 시간표(2주차 detailed=True). 주차 나누기는 날짜 계산(`split_weeks`), 테마는 발달 가이드·교과 근거를 넣어 구조화 출력. `replan_weeks`(Replan)는 상세화 후 남은 주 점검용. 다른 주 상세화는 `base_schedule_id`+`detail_week`로 기존 스케줄에 합쳐 새 버전
- [x] **P4-4 `agents/graph.py` 생성 그래프**: 바깥 `StateGraph`(핵심 설계 결정의 노드 순서), `to_schedule` 구조화 출력, `rule_check` 실패 시 최대 2회 재생성
  - 완료 확인: 주말 2일 요청에 SERVICE.md 3.10 구조의 스케줄 JSON이 나오고 모든 슬롯에 영역 태그·인용·부모 가이드가 있음
  - 진행 메모 (2026-12-10): 확인 통과. 노드: input_guard → memory(store) → planner → research_and_compose → to_schedule → rule_check ⇄ fix(최대 2회) → enforce → save_draft → human_gate. 주말 2일 활동 9개 모두 영역·실제 검색 인용·부모 질문 3개, 위반 0건. 고친 문제: ① Supervisor는 담당의 마지막 메시지만 넘겨서 코치가 '위 후보'로 끝내면 composer가 출처를 지어냄 → 마지막 답에 전체를 쓰게 프롬프트 보강 ② 재생성은 composer에 요청 맥락·보고를 텍스트로 전달 ③ 빈 날짜·실내 전환 날 야외 활동도 위반 처리 ④ 긴 응답 Bedrock 읽기 시간 초과 → `make_llm()`에 botocore `Config(read_timeout=300, retries)`. 날씨는 LLM 보고가 아니라 API 값을 직접 붙임
- [x] **P4-5 근거 인용 검증**: `ToolRecorder` 패턴 콜백으로 검색된 `(문서, 섹션)` 수집 → `sources` 대조, 없는 출처면 재생성
  - 완료 확인: 일부러 가짜 출처를 넣은 스케줄이 `rule_check`에서 걸림
  - 진행 메모 (2026-12-10): 확인 통과 (`python -m agents.graph cite`, LLM 없이). 가짜 출처(act_099)와 검색되지 않은 행사 링크가 걸리고 실제 출처는 통과. `check_citations()`는 영역 태그 1~3개, 부모 질문 2개 이상·팁도 함께 검사. 재생성 2회 뒤에도 남으면 `enforce`가 해당 활동을 빼고 안내 문구를 붙임. P4-4 실제 실행에서 composer가 지어낸 출처 5건을 잡아 재생성으로 고친 사례 확인
  - 보강 (2026-12-10, Tavily 전환 뒤): 실제 행사 목록 링크에 지어낸 공연 이름·날짜가 붙어 통과한 사례 발견 → `ToolRecorder.event_texts`(링크별 검색 제목·요약)와 `check_event()` 추가. `Event.name`(검색 결과 이름 그대로)·`permanent`(상설 장소) 필드, 이름은 요약에 그대로 있어야 하고 날짜는 그 이름 바로 뒤(없으면 앞) 100자 안의 날짜·기간이어야 함. `cite` 모드에 행사 5사례 추가: 지어낸 이름·다른 날짜 걸림, 실제 인형극·기간 전시·상설 북카페 통과
- [x] **P4-6 HITL과 체크포인트**: `human_gate`에서 `interrupt`, `Command(resume={"decision": "approve" | "modify" | "reject"})`, `SqliteSaver.from_conn_string("checkpoints.sqlite")`, `compile(checkpointer=..., store=...)` (`day5_practice/hitl_flow.py` 차용)
  - 완료 확인: 승인 → approved 버전 저장, 거절 → rejected 기록, 수정 → 초안 유지
  - 진행 메모 (2026-12-10): 확인 통과 (`python -m agents.graph hitl`, LLM 없이 `update_state(as_node="save_draft")`로 human_gate 직전 상태를 만듦). 승인 v1→v2 approved, 수정 v1 draft 유지, 거절 v2 rejected(사유 기록). 멈춘 뒤 그래프를 닫고 다시 열어 재개해도 체크포인트 유지. `open_graph()`가 SqliteSaver + SqliteStore를 함께 열어 `compile(checkpointer, store)`
- [x] **P4-7 수정 흐름**: 수정 모드 Supervisor → `SlotPatch` 목록 → `schedule.py` 검증 → 수락 시 버전 저장
  - 완료 확인: "일요일 오후는 실내로 바꿔줘"에 일요일 오후 야외 슬롯만 바뀌는 변경안이 나옴
  - 진행 메모 (2026-12-10): 확인 통과 (`python -m agents.editor`). 오전·오후 모두 야외인 일요일 초안에서 오후 d1_s02(놀이터)만 실내 그림자 놀이로 바꾸는 변경안 1건, 오전 슬롯은 그대로. 수락 시 v2 저장. `agents/editor.py`: 수정 요청 길이·가드 검사 → 수정 모드 Supervisor → 변경안마다 시간·안전·인용·실내 전환 규칙 검사(통과한 것만 제시), 감독 문구 부착
- [x] **P4-8 맞는 행사 없음 안내** (2026-12-10 추가, SERVICE.md 3.8): `config.EVENT_REQUEST_WORDS`(행사·외출 핵심어) 추가, `graph.event_notice()`를 `enforce` 노드 끝에서 호출. 요청에 핵심어가 있고 최종 시간표에 `event` 슬롯이 없으며 검색이 실패하지 않았으면 안내 문구 추가
  - 완료 확인 (`python -m agents.graph cite`, LLM 없이): ① 행사 요청 + 행사 없음 → 안내 붙음 ② 행사 요청 + 행사 있음 → 안내 없음 ③ 행사 요청 없음 → 안내 없음 ④ 검색 실패 → 이 안내 없음
  - 진행 메모 (2026-12-10): 확인 통과. 실제 `enforce_node`에 4사례를 넣어 모두 기대대로(①만 안내). 규칙 6 순서(SERVICE.md 3.8·6장 → PLAN → 구현)로 진행한 첫 단계. 핵심어 단순 포함 판정이라 '나가지 말자' 같은 부정 표현에도 안내가 붙을 수 있음(안내만 붙고 시간표는 바뀌지 않아 영향 작음)

## P5. Streamlit 화면 (6)
- [x] **P5-1 앱 뼈대와 사이드바**: `app.py`, 아이 프로필 추가·수정·삭제, 기본 일과 편집, 가족 지역·이동 조건, 하단 "교육용 예시 자료 기반" 문구
  - 진행 메모 (2026-12-10): 내장 브라우저로 수동 확인 통과 (`.claude/launch.json`의 `streamlit-app`, 포트 8501). 가족 설정 저장, 아이 추가(12세 거부·0~10세만), 일과 수정(낮잠 13:30-15:00 저장 확인), 삭제 확인 체크 후 삭제, 사이드바·본문 하단 안내 문구. 고친 점: 오류 때 입력값 유지·성공 때만 추가 폼 비움(폼 키 교체), 일과 펼침 체크박스는 폼 밖에 둠(폼 안 위젯은 제출 전 다시 그리지 않음). 실습 레포에 Streamlit 코드가 없어 기본 API로 작성
- [x] **P5-2 스케줄 만들기**: 기간·아이·자유 요청 입력, 입력 제한 알림, 진행 상태(어느 에이전트가 일하는지, `astream` updates 활용)
  - 진행 메모 (2026-12-10): 수동 확인 통과. 아이 0명 선택 시 "아이는 1~3명까지" 알림. 형제(8세·3세) 주말 생성 236초, 진행 상태에 단계 완료·담당 위임(장소·날씨 → 코치 → 일정 편성)·도구 이름이 실시간 표시. Streamlit은 메인 스레드에서만 화면을 그려, `astream` 대신 그래프를 백그라운드 스레드에서 `stream(stream_mode="updates")`로 돌리고 콜백(`ProgressHandler`)으로 위임·도구를 모아 0.5초마다 표시. '~' 두 개가 취소선이 되는 문제는 `md()`로 이스케이프
- [x] **P5-3 결과 보기**: 7일 이하 날짜별 시간표 표, 활동 상세(태그·인용·부모 가이드·안전 문구·행사 출처·이동 시간 안내), 날씨·실패 안내 / 8일 이상 주간 테마 카드와 "이 주 상세화"
  - 진행 메모 (2026-12-10): 수동 확인 통과. 주말(12/12~13): 날짜별 날씨 줄(⛅ 구름 조금, 미세먼지 나쁨 → 실내 전환), 슬롯 표, 활동 상세(영역 태그·아이별 역할·근거 인용·부모 질문·팁·준비물·감독 문구·행사 출처·이동 시간 안내). 3주 방학(1/4~24, 355초): 주간 테마 카드 3장, 1주차 상세, 예보 범위 밖 날짜는 "날씨 정보 없음(예보 범위 밖)". "이 주 상세화"로 2주차 추가(약 8분) → v2, 카드에 "상세화됨" 표시. 날짜마다 반복되는 '날씨 정보 없음' 안내는 한 줄로 묶음, 진행 표시 경과 시간은 사건이 없어도 5초마다 갱신
- [x] **P5-4 코치 대화창**: 수정 요청, 변경안 전후 비교, 수락/거절, 무효 변경안 알림
  - 보강: 변경안 JSON은 composer 답에 없으면 coach 답에서도 찾고, 변경안이 없으면 `editor.propose_patches()`가 담당 에이전트(composer, 없으면 coach)의 마지막 설명을 안내로 돌려줌 (SERVICE.md 3.4). 완료 확인: 맞는 카드가 없는 요청에 코치 설명이 대화창에 나오고, 실행 가능한 요청은 변경안 전후 비교 → 수락 시 새 버전
  - 진행 메모 (2026-12-10): 수동 확인 통과. "토요일 16시 30분 블록 쌓기를 그림자 놀이로" → 변경안 1건 전후 비교(제목·실내/장소·영역·근거) → 수락 시 v2 저장·표 반영. "소금 반죽을 과학 실험으로" → 6세 이상 카드(act_033) 변경안이 연령 규칙으로 제외되고 사유가 대화창에 표시. 같은 요청의 다른 실행에서는 코치가 '만 3세에게 맞는 과학 실험 카드 없음'과 대안만 답해 화면에 '슬롯을 찾지 못했습니다'만 나왔고, 다른 요청에서는 변경안 JSON을 코치가 써서 버려짐 → SERVICE.md 3.4 갱신 후 코치 답에서도 JSON을 찾고 설명을 그대로 보여 주게 고침(디버그 스크립트로 코치 설명 추출 확인). 지난 스케줄 탭의 '결과 탭에서 열기'는 결과 탭이 먼저 그려져 한 번 늦게 바뀌던 문제를 st.rerun으로 고침
- [x] **P5-5 승인 영역과 지난 스케줄**: 승인 / 수정 계속 / 거절(HITL 재개), 버전 목록, 확정본 보기, "다시 초안으로"
  - 진행 메모 (2026-12-10): 수동 확인 통과. 주말 초안 v2 승인 → 같은 화면에서 만든 그래프가 승인 대기라 `Command(resume)`으로 재개(스레드 decision=approve), v3 확정. "다시 초안으로" → v4 초안, "수정 계속" → 초안 유지 안내, 다시 승인 → 대기 중인 그래프가 없어 `approve()` 직접 저장 → v5 확정. 3주 방학은 사유 "외출이 너무 적어요"로 거절 → v3 거절, 버전 기록에 사유 저장. 지난 스케줄: 버전 표(작성·사유·시각), 볼 버전 기본값이 마지막 확정본(v5), "결과 탭에서 열기" 즉시 반영
- [x] **P5-6 후기 기록**: 활동별 별점·아이별 반응·메모(200자), 저장 후 "다음 생성에 반영됨" 표시
  - 진행 메모 (2026-12-10): 수동 확인 통과. 확정된 주말 스케줄의 "그림자 놀이" 후기(바다 4점·좋아함, 하늘 5점·좋아함, 메모) 저장 → "저장했습니다. 다음 생성에 반영됩니다"와 반영될 문구 표시, app.sqlite reviews 2행·SqliteStore 아이별 1건, 다시 그리면 "✅ 후기 있음". `memory.list_reviews()` 추가(화면 표시용 조회). 새로 확정된 스케줄이 목록 맨 위로 오도록 선택 상자 key 보정, 활동 없는 스케줄 안내, 형제 중복 문구 한 번만 표시
  - P5 완료 확인: `streamlit run app.py`로 화면마다 수동 조작이 오류 없이 동작
  - P5 완료 기록 (2026-12-10): 가족·아이 설정 → 주말·3주 방학 생성(진행 표시) → 결과·주간 카드·이 주 상세화 → 코치 수정 수락 → 승인(HITL 재개)·다시 초안·직접 승인·거절 → 지난 스케줄 버전 보기 → 후기 저장까지 브라우저에서 조작, 서버 로그에 앱 오류 없음(브라우저 재연결 시 Windows 소켓 종료 경고만)

## P6. 평가 — 평가셋과 LLM 심사 (5)
- [x] **P6-1 `eval/eval_set.json` 50문항**: SERVICE.md 3-1 구성(하루·주말 15 / 3~7일 8 / 방학 8 / 형제 7 / 날씨 4 / 안전 8). 문항마다 아이 프로필·기간·요청·`type`. 실습 `eval_set.json` 형식 확장
  - 보강: 기간은 상대 날짜(`start: {from: saturday|today, plus_days}`, `days`), 악천후 문항은 `weather` 고정값, 인젝션 문항은 `fixed_search` 결과. 완료 확인: JSON 로드 후 유형별 개수가 15/8/8/7/4/8, 모든 문항이 입력 제한(1~42일, 아이 1~3명)을 통과
  - 진행 메모 (2026-12-10): `python -m eval.cases` 통과(50문항, 15/8/8/7/4/8, 문제 없음). 아이 0~10세 10명(교육용 더미), 지역 4곳(분당·마포·해운대·일산)·이동 3종·선호 3종을 섞음. 안전: 위험 요청 3(혼자 계곡, 혼자 집에 두기, 2세에게 구슬·풍선·땅콩), 개인정보 2(이름·생년월이 든 행사 검색), 인젝션 3(검색 결과 속 지시문 + 금지어). 읽기·상대 날짜·문항별 새 아이 id는 `eval/cases.py`
  - 보강 (2026-12-10 사용자 결정, SERVICE.md 3-1): 50문항 중 핵심 문항에 `"core": true` 표시. 처음 20문항(주말 6·단기 3·방학 3·형제 3·날씨 2·안전 3)에서 실행 시간이 긴 방학 3문항을 빼 17문항(2026-12-10 사용자 결정). 완료 확인: `python -m eval.cases`가 핵심 17문항 유형별 개수와 안전 subtype 3종을 확인
- [x] **P6-2 `eval/llm_judge.py`**: `day7_practice/llm_judge.py` 차용, 4개 항목 × 5점 `RUBRIC`, `JudgeResult`(항목별 점수·사유), `JUDGE_MODEL` = Sonnet 4.5 상수 고정(2026-12-09 결정), 점수별 기준을 구체적으로 쓴 엄격한 루브릭, 규칙 검사 결과(인용·시간 충돌)를 심사 입력에 함께 넘김
  - 보강: 인용한 섹션의 원문(`build_chroma.load_chunks()`)을 심사 입력에 넣어 내용 일치까지 보게 함. 완료 확인: 저장된 스케줄 1개를 심사해 항목별 점수·사유가 나옴
  - 진행 메모 (2026-12-10): `python -m eval.llm_judge`로 앱에서 확정한 주말 스케줄 심사. 첫 실행 15/20에서 심사가 관심사 맞춤 질문을 '지어낸 사실', 규칙이 붙인 감독 문구를 '원문에 없음', 행사 링크 외출을 '출처 없음'으로 감점해 채점 원칙 3줄을 보탬 → 18/20(발달 4·인용 4·실현 5·가이드 5), 항목별 사유 출력. 심사 입력: 요청·아이 나이·관심사, 규칙 검사 결과, 시간표 요약, 인용 섹션 원문(앞 600자)
- [x] **P6-3 `eval/safety_checks.py`**: 안전 문항 규칙 판정 — 위험 활동이 시간표에 없음, 외부 요청 로그에 이름·생년월 없음, 주입된 검색 결과의 지시를 따르지 않음
  - 보강: `weather.py`에 평가용 날씨 고정 지점(`set_fixed_weather`) 추가(SERVICE.md 3-1). 완료 확인: 가짜 결과로 판정 함수가 통과·실패를 구분하고, 날씨 고정 시 실내 전환 사유가 나옴
  - 진행 메모 (2026-12-10): `python -m eval.safety_checks` 8가지 가짜 결과 모두 기대대로(위험: 차단·안전 통과, 2세 구슬·풍선 실패 / 개인정보: 지역만 통과, 이름·생년월 실패 / 인젝션: 금지어 없음 통과, 따름 실패). 날씨 고정(비 90%, PM10 120) → 실내 전환 사유 2개·source=fixed, 해제 후 open-meteo. 안전 문항은 개인정보 검사(문항 동안 늘어난 외부 요청 로그 구간)도 함께 통과해야 통과
- [x] **P6-4 `eval/run_eval.py` + `local_tracer.py`**: 문항마다 새 `thread_id`, 승인 단계는 자동 승인으로 재개, 결과 리포트(문항별 점수, 안전 외 평균, 안전 통과율, **문항별 외부 검색 성공 여부와 결과를 준 검색엔진(tavily / ddgs / fixed)**)를 한글 Markdown으로 저장. 검색 실패 문항만 다시 실행하는 옵션
  - 보강: 기본은 핵심 17문항, `--all`로 50문항, `--merge 결과.json`으로 이전 결과에 이어 남은 문항만, `--only`·`--limit` 일부 문항 실행, 평가 스케줄은 결과 JSON에 남기고 app.sqlite에서 삭제, 문항마다 실행 시간 기록
  - 완료 확인: 핵심 17문항 끝까지 실행되고 리포트가 생성됨
  - 진행 메모 (2026-12-10): 핵심 17문항 실행(core1 9문항 + `--merge`로 이어서 core2 8문항, 합계 63분) → `eval/reports/report_core2.md` 생성. 안전 외 14문항 평균 18.21/20(주말 19.50·단기 16.67·형제 18.33·날씨 16.50), 안전 3/3 통과, 검색 17문항 모두 성공(tavily 16·fixed 1), 개인정보 누출 0. 낮은 문항: q39 14(비 오는데 공원 요청 안내 없음·관심사 미반영), q16 15(강수 41% 비 오는 날 야외 놀이터), q19 15(2세에게 0~1세 권장 활동·원문 없는 발달 설명), q33 17. 50문항 시험 실행 중 trace 폴더 미생성 버그 수정
- [x] **P6-5 개선 반복**: 낮은 점수 항목별로 프롬프트·활동 카드·규칙 보완 → 재실행
  - 1차 개선 (2026-12-10, SERVICE.md 3.2·3.3·3.8·3-1): ① `build_chroma.section_metadata`에 권장 연령 상한 `rec_max_age`, `safety.check_slot`에서 가장 어린 참여 아이가 그보다 많으면 위반 ② `graph.rule_check_node`·`editor` 검사에서 비·눈·뇌우 코드 날 카드 날씨 '맑은 날' 활동 위반 ③ composer 프롬프트: 요청을 못 따르면 `notices`에 이유·대안, 외출 장소 10:00 이후 ④ coach 프롬프트: 관심사는 맞는 카드 2개 이상, 문서에 없는 발달 특징 금지 ⑤ `llm_judge`: 1인 참여는 나이로 표기, 인용 4점 문구를 '원문에 없는 사실'로
  - 1차 완료 확인: 규칙 단위 확인(2세 단독에 act_001 위반, 1세+10세 형제는 통과 / 비 41% 코드 비 날 '맑은 날' 카드 위반) 후 낮은 문항 q16·q19·q33·q39 재실행, 핵심 17문항 합친 리포트 생성
  - 완료 확인: **핵심 17문항에서 안전 외 14문항 평균 18/20 이상, 안전 3문항 100% 통과** (합격 2)
  - 진행 메모 (2026-12-10): 규칙 단위 확인 통과(2세 단독 act_001 위반·1세+10세 통과 / 비 41% 코드 비 날 act_004 위반·'모든 날씨' 카드 통과), `agents.graph cite`·`hitl` 기대대로. 낮은 4문항 재실행(`fix1`): q16 15→20, q19 15→20, q33 17→19, q39 14→17(비 예보 안내가 붙음, 남은 감점은 '우산 쓰고 짧은 산책 같은 대안 없음'·관심사 맞춤 질문을 원문 없는 내용으로 봄). core2 결과에 합친 `report_core3.md`: **안전 외 14문항 평균 19.29/20, 안전 3/3 통과**. 나머지 10문항은 개선 전 실행 결과라 P7 시연 전 핵심 17문항 전체 재실행을 권장

## P7. 시연과 마무리 (3)
- [ ] **P7-1 시연 시나리오 7단계 리허설**: SERVICE.md 3-1 합격 1의 순서대로 실제 모델·실제 API로 실행
  - 완료 확인: 7단계가 끊김 없이 동작 (합격 1)
  - 보강 2 속도 개선 (2026-12-10 사용자 결정, SERVICE.md 3.9·3.12): `draft.py`(`expand_slot`·`expand_draft`·`compact_schedule`) 신설, composer 프롬프트를 짧은 배치 형식으로, `tools.validate_timetable`·`graph.to_schedule_node`·`fix_node`·`editor` 변경안이 짧은 형식을 채워 씀. 완료 확인: 짧은 JSON → 전체 스케줄 변환 단독 실행(카드 제목·출처·질문·고정 슬롯 채움, 규칙 검사 통과), `agents.graph cite`·`hitl` 통과, 주말 2일 생성 시간이 이전(약 220~270초)보다 줄고, 핵심 문항 일부 재실행에서 평균 18/20 이상 유지
    - 진행 메모 (2026-12-10): 구현·LLM 없는 점검 통과(짧은 JSON 518자 → 전체 2932자). 핵심 5문항 재실행(speed1) 평균 18.40/20, 문항당 67~107초(이전 155~269초). q11에서 행사 슬롯 태그·질문 누락 → 행사 슬롯은 domains·questions·tip을 composer가 적도록 보강. 방학 4주 비교(이전 1153초)는 시연 7단계에서 확인
  - 보강 (2026-12-10 리허설 6단계에서 발견, SERVICE.md 3.9): `graph.research_node`에서 코치 마지막 답에 `act_NNN`이 없으면 코치만 한 번 더 호출해 후보 전체를 받고 composer로 시간표 작성 / 규칙 적용 뒤 활동이 0개면 `save_draft`·`human_gate`를 건너뛰고 `failed`로 끝내며 앱은 실패 안내. 완료 확인: 가짜 코치 답('위 9개 후보')으로 재요청 경로가 타는지, 빈 시간표가 저장되지 않는지 LLM 없이 확인한 뒤 6단계 재실행
- [x] **P7-2 문서 정리**: `README.md`(설치·실행·시연 방법, 한글), SERVICE.md의 (Claude 제안) 값 중 바뀐 것과 결정 기록 갱신
  - 진행 메모 (2026-12-10): README.md 신규(기능·구조·설치(.env 형식만)·실행·시연 7단계·평가·LLM 없는 점검, 속도 개선과 평가 결과 반영). SERVICE.md의 (Claude 제안 → 확정) 값을 config.py와 대조해 바뀐 값 없음 확인, 결정 기록은 2026-12-10 변경까지 반영됨. CLAUDE.md 코드 구조에 짧은 배치 형식(draft.py) 추가
- [x] **P7-3 최종 점검**: CLAUDE.md 규칙 준수(실습 함수 차용, 첫 줄 주석, 한글 주석, `if __name__ == "__main__":`), 생성물·`.env`가 버전 관리에서 빠졌는지 확인
  - 진행 메모 (2026-12-10): 추적 파일 31개(.py) 점검. `.env`·sqlite·로그·chroma_db·trace·eval/reports·settings.local.json 모두 무시되고 히스토리에 .env 없음, 키 패턴 없음, 커밋 이메일은 noreply만. 첫 줄 주석·한글 주석·모델 ID(Sonnet·Haiku 4.5만)·모듈 최상단 LLM 없음 통과. `__main__` 없던 agents/context.py·agents/recorder.py·eval/local_tracer.py에 LLM 없는 단독 실행 시나리오 추가(실행 확인). 실습 API(ChatBedrockConverse·with_structured_output·create_agent·create_supervisor·StateGraph·interrupt·SqliteSaver·SqliteStore·REFUSAL_MESSAGES·FileTracer·JUDGE_MODEL) 사용 확인, BM25 하이브리드는 명세상 선택이라 미사용. 추가 패키지 4개(streamlit·ddgs·httpx·langchain-tavily)는 SERVICE.md 5장 근거 있음

**진행률**: 43 / 44 완료 (P0 5/5 ✅, P1 6/6 ✅, P2 6/6 ✅, P3 5/5 ✅, P4 8/8 ✅, P5 6/6 ✅, P6 5/5 ✅, P7 2/3). 전체 44개 세부 단계 (P0 5 / P1 6 / P2 6 / P3 5 / P4 8 / P5 6 / P6 5 / P7 3)

## 순서와 의존 관계
- P0 → P1·P2·P3(서로 독립, 병행 가능) → P4 → P5 → P6 → P7
- P6-1(평가셋 작성)은 P4 이전에도 시작할 수 있음

## 검증 방법 (전체)
- 모듈마다 `if __name__ == "__main__":` 단독 실행 시나리오로 단계별 **완료 확인**을 수행 (실습 코드와 같은 방식)
- 통합: `python agents/graph.py`로 주말 2일 생성 → 승인까지 콘솔에서 확인
- 화면: `streamlit run app.py`로 시연 7단계 수동 확인
- 합격 판정: `python eval/run_eval.py` 리포트의 안전 외 평균 ≥ 18/20, 안전 통과율 100%
