# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# 아이 주말·방학 스케줄 생성앱 (MiniPjt)

## 프로젝트 문서
- 서비스 명세: [SERVICE.md](SERVICE.md) — 기능, 에이전트 구조, 완성 기준의 기준 문서
- 인터뷰 결과: [interview.md](interview.md)
- 구현 계획과 진행률: [PLAN.md](PLAN.md) — 세부 단계를 끝내면 `[ ]`를 `[x]`로 바꾸고 진행률을 갱신

## 개발 명령 (Windows PowerShell, 프로젝트 전용 `.venv`, Python 3.14)
- 한글 출력이 깨지지 않게 먼저: `$env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.Encoding]::UTF8`
- 테스트 프레임워크·린터는 없습니다. **모듈마다 `__main__` 단독 실행 시나리오가 PLAN.md의 "완료 확인"** 입니다: `.\.venv\Scripts\python.exe -W ignore schedule.py` (`-W ignore`는 langchain-community 경고 숨김)
- `agents/` 안의 모듈은 프로젝트 루트에서 패키지로 실행: `.\.venv\Scripts\python.exe -W ignore -m agents.scout`
- 자격 증명·Tavily 키 유무·Bedrock 연결 확인: `check_env.py` (`.env`는 내용을 읽지 말 것)
- 평가 실행: `.\.venv\Scripts\python.exe -W ignore -m eval.run_eval` (핵심 17문항, 약 1시간, 실제 Bedrock·Tavily 호출). `--only q16,q39`·`--all`(50문항)·`--merge 결과.json`(끝난 문항 건너뜀)·`--report-only 결과.json`. 결과와 리포트는 `eval/reports/`(git 제외). LLM 없는 점검은 `-m eval.cases`, `-m eval.safety_checks`
- 화면 실행: `.\.venv\Scripts\python.exe -W ignore -m streamlit run app.py` (`.claude/launch.json`의 `streamlit-app`, 포트 8501). 생성은 그래프를 백그라운드 스레드에서 돌리고 메인 스레드가 진행을 그립니다. 탭은 위에서부터 그려지므로 뒤 탭에서 고른 값을 앞 탭에 반영하려면 `st.rerun()`
- RAG 재적재: `docs/*.md`를 고치면 `build_chroma.py`를 다시 실행 (`chroma_db/`를 지우고 새로 만듦, 청크 82개 기준)
- 실제 Bedrock·Open-Meteo·웹 검색을 호출하는 모듈: `safety.py`(LLM 판별), `weather.py`, `search.py`, `tools.py`, `rag.py`. 자체 점검에서 만든 임시 sqlite는 스스로 지웁니다.

## 코드 구조 (여러 파일을 봐야 보이는 것)
- **값의 원천**: 기준값은 모두 `config.py`, 모델 ID와 `make_llm()`·`get_text()`는 `common.py`. 안전 규칙(연령 금지·감독 키워드, 위험 요청 정규식)은 `data/safety_rules.json`이 원천이고 `docs/safety_guide.md`는 RAG용 설명입니다.
- **저장소 4개**: `app.sqlite`(`db.py` 스키마: 프로필, 가족, 스케줄 버전, 후기 원본) / `store.sqlite`(`memory.py`, SqliteStore 장기 기억, 네임스페이스 `("children", child_id, "reviews")`) / `checkpoints.sqlite`(그래프, P4) / `chroma_db/`. 후기는 app.sqlite에 먼저 쓰고 Store는 실패해도 기록만 남깁니다.
- **인용 키**: `build_chroma.py`는 Markdown 섹션 1개 = 청크 1개로 나누고 `cite = "문서 > 섹션"`을 붙입니다. 이 키가 `rag.format_docs()`의 `[출처: ...]`, 스케줄 `Source`, 근거 인용 검증(P4-5)을 잇습니다. 활동 카드 헤더는 `## act_0NN 활동명` 형식이고 `safety.card_index()`가 같은 파서로 카드 메타데이터를 읽습니다.
- **스케줄 모델**(`schedule.py`): 30분 슬롯, `kind`(activity/meal/nap/rest)와 `fixed`, 참여 아이 `children`(빈 목록 = 모두). 겹침은 같은 아이가 참여하는 슬롯끼리만 검사합니다(형제 낮잠 차이). 수정은 전체 재생성이 아니라 `SlotPatch`(변경 전 스냅샷 포함)로만 하고, 버전 저장은 `db.transaction()` 한 트랜잭션입니다.
- **안전 검사 2층**: `validate_schedule()`(시간 규칙)과 `safety.check_schedule()/enforce_schedule()`(가장 어린 참여 아이 기준 연령 규칙, 카드 `min_age`, 활동 카드도 출처 링크도 없는 활동 제거, 감독 문구). LLM이 아니라 규칙으로 판정합니다.
- **개인정보 경로**: 에이전트에는 `profiles.child_context()`(이름·생년월 없음)만 넘깁니다. 도구(`tools.py`)는 아이 정보·이름·지역을 LLM 인자가 아니라 `RunnableConfig["configurable"]`(`children`, `private`, `region`, `lat/lon`, `excluded_ids`)로 받습니다. 외부 요청 직전 `safety.check_outbound()`, 나간 요청은 `external_requests.log`에 남깁니다.
- **외부 호출**: `weather.py`(Open-Meteo 지오코딩 → 일별 예보 16일·미세먼지 약 5일, `indoor_reasons`로 실내 전환) / `search.py`(제공자 순서: `TAVILY_API_KEY`가 있으면 Tavily → 실패·결과 없음이면 `ddgs` `backend="auto"`(1회 재시도), `SearchOutcome.provider`와 외부 요청 로그에 검색엔진 기록, `set_provider(FixedSearch(...))`가 평가용 결과 주입·실패 재현 지점). 실패 시 더미 없이 "정보 없음" 안내만 돌려줍니다.
- **생성 그래프**(`agents/graph.py`): `input_guard → memory(store) → planner(8일 이상만 주간 테마) → research_and_compose(Supervisor: scout → coach → composer) → to_schedule → rule_check ⇄ fix(composer만, 최대 2회) → enforce → save_draft → human_gate(interrupt)`. `open_graph()`가 SqliteSaver·SqliteStore를 열어 compile합니다. 실행 config는 `agents/context.make_run_config()`로 만듭니다.
- **Supervisor 함정**: `create_supervisor`는 하위 에이전트의 **마지막 메시지만** 다음 담당에게 넘깁니다. 프롬프트에 "마지막 답에 전체를 쓴다"를 지키지 않으면 composer가 출처를 지어냅니다. 결과 추출은 `last_agent_text()`(handoff 'Transferring back' 메시지 건너뜀).
- **근거 인용 검증**: `ToolRecorder`(`agents/recorder.py`)가 도구 결과의 `[출처: ...]`와 행사 링크별 검색 제목·요약(`event_texts`)을 모으고, `check_citations()`가 스케줄의 출처·링크가 그 안에 있는지, `check_event()`가 행사 이름(`Event.name`)이 그 요약에 그대로 있고 날짜가 그 이름에 딸린 날짜·기간인지(상설 장소 `permanent`는 이름만) 검사합니다. 요약 형식은 `tools.wrap_search_results()`와 `recorder.EVENT_PATTERN`이 맞물려 있습니다.
- **짧은 배치 형식**(`draft.py`): composer는 시각·`activity_id`·참여 아이·역할·맞춤 질문 1개만 쓰고 마지막 답에 JSON을 다시 쓰지 않습니다. 그래프는 `ToolRecorder.timetables`(validate_timetable 입력)에서 JSON을 가져와 `expand_draft()`로 카드 제목·출처·부모 가이드·고정 슬롯·slot_id를 채웁니다. 행사 슬롯만 domains·questions·tip을 composer가 적습니다. 재생성 때는 `compact_schedule()`로 직전 시간표를 짧게 보여 줍니다.
- **대화 수정**(`agents/editor.py`): 수정 모드 Supervisor → `SlotPatch` → 변경안마다 시간·안전·인용 규칙 검사 → 화면에서 수락 시 `schedule.accept_patch()`가 새 버전 저장.
- **LLM 없이 도는 확인**: `python -m agents.graph cite`(인용 검증), `python -m agents.graph hitl`(승인·수정·거절과 재시작 후 재개). `weekend`/`long` 모드와 `agents.editor`는 실제 Bedrock을 호출해 한 번에 수 분 걸립니다.

## 규칙 1. 언어와 기반 스택
- **모든 문서는 한글로 작성합니다.** 명세·기획 문서(SERVICE.md 등), README, 평가셋과 리포트, 코드 주석과 docstring, 화면 문구, 에이전트 프롬프트가 모두 해당합니다. 코드 식별자, 패키지·API 이름, 모델 ID처럼 원래 영어인 고유 명칭은 그대로 둡니다.
- 구현 언어는 **Python**입니다.
- 교육 실습 프로젝트 `C:\Users\SDS\Desktop\sds-ax-practice`(day1~day7)의 코드가 이 프로젝트의 **기반 스택**입니다.
- 패키지는 실습 레포의 `requirements.txt`를 기준으로 씁니다. 그 밖의 패키지(예: `streamlit`, DuckDuckGo 검색 패키지)는 SERVICE.md에 근거가 있을 때만 추가하고, 추가 사실을 사용자에게 알립니다.
- `.env`는 실습 레포 루트의 AWS 자격 증명 형식(`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`)을 따르고, 행사 검색용 `TAVILY_API_KEY`를 더합니다(사용자가 직접 입력, 없으면 `ddgs`로만 검색). 자격 증명 값은 코드, 로그, 커밋에 넣지 않습니다.

## 규칙 2. 실습 코드의 함수를 차용한다
- 새 기능을 구현하기 전에 **대응하는 실습 파일을 먼저 읽고**, 그 파일에서 쓴 함수와 클래스, 호출 방식을 그대로 가져다 씁니다. 실습에 없는 방식을 새로 만드는 것은 실습 코드로 해결할 수 없을 때만 하고, 그 이유를 코드 주석이나 답변에 남깁니다.
- 기능별 참고 실습 파일:

  | 구현할 것 | 참고할 실습 파일 | 차용할 함수·API |
  |---|---|---|
  | LLM 호출 | `day6_practice/final_scenario.py`, `day7_practice/plan_and_execute.py` | `ChatBedrockConverse(model=..., region_name="us-east-1", temperature=0)`, `get_text(message)` |
  | 구조화 출력 | `day5_practice/guards_input.py`, `day7_practice/plan_and_execute.py` | pydantic `BaseModel` + `Field(description=...)`, `llm.with_structured_output(...)` |
  | RAG 적재 | `day6_practice/build_chroma.py` | `TextLoader`, `RecursiveCharacterTextSplitter`, `BedrockEmbeddings(model_id="amazon.titan-embed-text-v2:0")`, `Chroma.from_documents`, `FILE_META` 메타데이터 패턴 |
  | RAG 검색 | `day2_practive/load_db.py`, `day2_practive/hybrid.py`, `day6_practice/final_scenario.py` | `Chroma(persist_directory=..., embedding_function=..., collection_name=...)`, `as_retriever(search_kwargs={"k": 3})`, `BM25Retriever` + `korean_tokenizer`(kiwi) + `EnsembleRetriever`, `[출처: ...]` 형식의 검색 결과 문자열 |
  | 도구 | `day4_practice/tools_basic.py`, `day6_practice/final_scenario.py` | `@tool` 데코레이터, docstring을 도구 설명으로 사용, 결과는 문자열 반환 |
  | 그래프 | `day3_practice/*`, `day5_practice/hitl_flow.py` | `TypedDict` State + `Annotated[list, add_messages]`, `StateGraph`, `add_node`, `add_conditional_edges`, `START`/`END` |
  | 전문 에이전트·Supervisor | `day6_practice/final_scenario.py`, `day6_practice/hierarchical_demo.py` | `create_agent(llm, tools, system_prompt=..., name=...)`, `create_supervisor([...], model=..., prompt=...)` 뒤 `.compile()`, 프롬프트의 `[배분 기준]`·`[규칙]` 구조 |
  | Plan-and-Execute | `day7_practice/plan_and_execute.py` | `Plan`/`Replan` 구조화 출력, `planner → execute → replan → finalize` 노드 구성, `past_steps`의 `add` 리듀서, `recursion_limit` |
  | HITL 승인 | `day5_practice/hitl_flow.py` | `interrupt({...})`, `Command(resume=...)`, approve/modify/reject 3갈래, `graph.get_state(config)` |
  | 체크포인트 | `day5_practice/hitl_flow.py`, `day5_practice/checkpointer_basic.py` | `SqliteSaver.from_conn_string("checkpoints.sqlite")`, `thread_id` config |
  | 장기 기억 | `day7_practice/long_term_memory.py` | `store.put/get/search(namespace, key)`, `compile(checkpointer=..., store=...)`, 노드 시그니처 `(state, config, *, store)` |
  | 입력 가드레일·거절 | `day5_practice/guards_input.py`, `day5_practice/guards_refusal.py` | `rule_check` → `llm_check` 2단계 `input_guard`, `REFUSAL_MESSAGES` 고정 문구, `log_block` 내부 기록 |
  | 실행 추적 | `day7_practice/local_tracer.py` | `FileTracer(BaseCallbackHandler)` JSONL 기록 |
  | 평가 | `day7_practice/run_eval.py`, `day7_practice/llm_judge.py`, `day7_practice/eval_set.json` | `ToolRecorder` 콜백, `JUDGE_MODEL` 상수 고정, `RUBRIC` 문자열 + `with_structured_output(JudgeResult)`, 문항마다 새 `thread_id` |
  | API 서버(필요할 때만) | `day6_practice/api_server.py` | FastAPI `lifespan` |

- 모델 ID는 실습 코드에서 쓴 값만 씁니다: `us.anthropic.claude-sonnet-4-5-20250929-v1:0`(기본), `us.anthropic.claude-haiku-4-5-20251001-v1:0`(가드레일처럼 가벼운 판별). 모델 ID는 모듈 상단 상수(`MODEL`, `JUDGE_MODEL`)로 둡니다.
- `get_text(message)`는 실습 코드 본문을 그대로 쓰되, 이 프로젝트에서는 공통 모듈 한 곳에 두고 import 합니다 (실습처럼 파일마다 복사하지 않음).

## 규칙 3. 코딩 스타일은 실습 코드를 기준으로 한다
- **파일 첫 줄**: `# 파일명.py - 한 줄 설명` 주석 (또는 같은 형식의 모듈 docstring)
- **import 순서**: 표준 라이브러리 → `dotenv` → `langchain_*` / `langgraph*` → 프로젝트 모듈. import 직후 `load_dotenv()`를 호출합니다.
- **구역 나누기**: `# ---------- 1) State ----------` 같은 번호 붙은 구분 주석으로 파일 안의 단계를 나눕니다.
- **주석과 docstring은 한국어**로 씁니다. docstring은 한두 문장으로 "무엇을 하는지"를 적고, 주석은 "왜 이렇게 했는지"(실수하기 쉬운 지점, 정책 결정)를 적습니다.
- **타입 힌트**: 함수 인자와 반환값에 붙입니다 (`def rule_check(text: str) -> tuple[bool, str]:`). 내장 제네릭(`list[str]`, `tuple[bool, str]`)을 씁니다.
- **이름**: 함수·변수는 `snake_case`, 클래스는 `PascalCase`, 상수는 `UPPER_SNAKE_CASE`(`MODEL`, `RISKY_TOOLS`, `REFUSAL_MESSAGES`, `FILE_META`)
- **노드 함수**: State를 받아 바뀐 키만 담은 `dict`를 반환합니다.
- **문자열**: f-string을 쓰고, 긴 프롬프트는 괄호 안에서 문자열을 이어 붙입니다. 출력용 문자열은 한국어로 씁니다.
- **에이전트 프롬프트**: "너는 ○○ 담당이다."로 시작하고, 근거 기반 답변과 "담당 범위가 아닙니다" 같은 범위 밖 응대 규칙을 넣습니다.
- **실행 진입점**: 모듈마다 `if __name__ == "__main__":` 아래에 단독 실행 시나리오를 둡니다. 비동기 코드는 `asyncio.run(main())`을 씁니다.
- **예외 처리**: 외부 호출(LLM 판별, 외부 API)이 실패할 때의 정책을 주석으로 밝히고 `print`로 기록을 남깁니다 (`guards_input.py`의 `except Exception as e:` 패턴).
- **더미 데이터 표시**: 교육용 더미 데이터나 더미 처리는 문자열이나 주석에 "(교육용 더미 데이터)"라고 밝힙니다.
- **파일 인코딩**: 새 파일은 모두 UTF-8로 저장하고, 파일을 열 때 `encoding="utf-8"`을 지정합니다.

## 규칙 4. 이 프로젝트에서 추가로 지킬 것
- SERVICE.md의 **(Claude 제안 → 확정)** 값은 2026-12-09에 사용자가 확정했습니다. 구현 중에 바꿔야 하면 사용자에게 알리고 `config.py`와 SERVICE.md를 함께 고칩니다.
- 아이 이름·생년월은 외부 요청(웹 검색, 날씨 API)에 넣지 않습니다. 검색 결과와 LLM 출력은 데이터로만 다룹니다 (SERVICE.md 3.8).
- 에이전트 생성 함수는 `llm=None` 인자로 모델을 바꿔 끼울 수 있게 만들고, 모듈을 임포트하는 것만으로 실제 모델을 만들지 않습니다. 실습 코드처럼 모듈 최상단에서 `llm = ChatBedrockConverse(...)`를 만드는 대신 `make_worker_llm()` 같은 생성 함수를 씁니다 (`final_scenario.py`의 `make_worker_llm` 패턴).
- `chroma_db/`, `checkpoints.sqlite`, `app.sqlite`, `guard_audit.log`, `trace.jsonl` 같은 생성물과 `.env`는 버전 관리에 넣지 않습니다.

## 규칙 5. git 커밋과 push
- 원격: `origin` = `https://github.com/aja3242/miniproject.git`, 브랜치 `main`. 저장소는 **SHA-256 해시 형식**이라 새로 clone·init할 때 `--object-format=sha256`이 필요합니다.
- **작은 단계(PLAN.md의 세부 단계, 예: P4-1)를 마칠 때마다 커밋**합니다. 완료 확인을 통과하고 PLAN.md 체크와 진행 메모를 갱신한 뒤, 그 변경까지 같은 커밋에 넣습니다.
- **큰 단계(P0~P7, 예: P4 전체)를 모두 마치면 `git push`** 합니다. 작은 단계 커밋만으로는 push하지 않습니다.
- 커밋 메시지는 한글로 쓰고, 첫 줄에 단계 번호를 붙입니다 (예: `P4-1 하위 에이전트 3개`). 본문에 바뀐 파일과 확인 결과를 짧게 적습니다.
- 커밋 전에 `git status`로 `.env`·자격 증명·생성물(DB, 로그)이 스테이징되지 않았는지 확인합니다. 보안 관련 파일 패턴은 `.gitignore`에 추가해 막습니다.
- 작성자 설정은 저장소 로컬(`aja3242`, GitHub noreply 이메일)을 씁니다. 실제 이메일을 커밋에 넣지 않습니다.

## 규칙 6. 기능 변경은 문서 먼저 (SERVICE.md → PLAN.md → 구현)
- **모든 기능 변경**(새 기능, 동작·규칙 검사·프롬프트·외부 서비스·데이터 모델 변경, 검증 중 발견한 문제의 수정)은 아래 순서를 지킵니다. 코드부터 고치고 문서를 나중에 맞추지 않습니다.
  1. **SERVICE.md**: 바뀌는 기능 설명을 해당 장에 고치고, 6장 결정 기록에 날짜·결정·이유를 한 행 추가합니다.
  2. **PLAN.md**: 구현할 세부 단계를 `[ ]`로 추가하거나 기존 단계에 보강 항목을 적고, 완료 확인 기준을 씁니다. 단계 수가 바뀌면 진행률도 고칩니다.
  3. 사용자에게 바뀐 명세와 계획을 짧게 알린 뒤 **구현**합니다. 완료 확인을 통과하면 PLAN.md에 `[x]`와 진행 메모를 남기고 규칙 5대로 커밋합니다.
- 오타 수정, 주석·출력 문구 다듬기, 동작이 바뀌지 않는 리팩터링, 완료 확인용 임시 스크립트는 예외입니다.
- 명세에 없는 동작을 구현 중에 새로 정해야 하면 멈추고 1단계로 돌아갑니다.
