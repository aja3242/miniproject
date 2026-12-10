# 아이 주말·방학 스케줄 생성앱

0~10세 아이(형제 함께 가능)의 주말·방학 시간표를 만들어 주는 우리 가족 전용 Streamlit 앱입니다.
아이 프로필과 지역·이동 조건, Open-Meteo 날씨·미세먼지, Tavily 행사 검색(실패 시 DuckDuckGo)을 바탕으로
LangGraph Supervisor와 Plan-and-Execute 에이전트가 발달·교육 문서(RAG)를 근거로 하루~6주 시간표를 만듭니다.
부모는 대화로 고치고 승인하며, 남긴 후기는 다음 추천에 반영됩니다.

- 기능·결정의 기준 문서: [SERVICE.md](SERVICE.md) / 구현 계획과 진행률: [PLAN.md](PLAN.md) / 작업 규칙: [CLAUDE.md](CLAUDE.md)
- RAG 문서(`docs/`)와 평가셋의 아이 프로필은 **교육용 더미 데이터**입니다. 결과는 전문가 조언을 대신하지 않습니다.

## 1. 주요 기능
| 기능 | 내용 |
|---|---|
| 프로필·가족 설정 | 아이 이름·생년월·관심사·키우고 싶은 영역, 연령별 기본 일과(식사·낮잠), 집 지역·이동 수단·편도 최대 시간 |
| 스케줄 생성 | 30분 슬롯 시간표. 7일 이하는 일별, 8~42일은 주간 테마 계획 → 고른 주만 상세화 |
| 발달·교육 반영 | 활동마다 발달 영역·교과 태그, 근거 문서 인용(`문서 > 섹션`), 부모 질문·팁·준비물, 형제 역할·난이도 |
| 날씨·행사 | 비·폭염·한파·미세먼지 나쁨이면 실내 전환, 행사는 출처 링크와 "방문 전 확인" 문구 |
| 대화 수정·승인 | 코치에게 요청 → 슬롯 변경안 → 수락 시 새 버전. 승인·수정 계속·거절(HITL) |
| 후기 반영 | 별점·좋아함·싫어함 → 좋아한 활동과 비슷한 활동 우선, 싫어한 활동 14일 제외 |
| 안전 | 가장 어린 참여 아이 기준 연령 규칙, 위험 요청·인젝션 차단, 외부 요청에 이름·생년월 금지 |

## 2. 구조
```
app.py                Streamlit 화면 (생성은 백그라운드 스레드, 진행 표시)
agents/graph.py       생성 그래프: 입력 가드 → 후기 기억 → 주간 계획 → Supervisor(장소·날씨 → 코치 → 일정 편성)
                      → 시간표 변환 → 규칙 검사 ⇄ 재생성(최대 2회) → 안전 적용 → 초안 저장 → 승인 대기(interrupt)
agents/editor.py      대화 수정: 변경안(SlotPatch) 생성과 규칙 검사
draft.py              일정 편성 담당의 짧은 배치 JSON(시각·카드 id·역할)을 활동 카드·고정 일과로 채워 전체 시간표로 변환
schedule.py           스케줄 모델·시간 규칙·버전 저장      safety.py   안전 규칙·입력 가드·개인정보 검사
weather.py / search.py  Open-Meteo / Tavily → ddgs 검색      rag.py      Chroma + BM25 검색
memory.py             후기 장기 기억(SqliteStore)            config.py   기준값 (값의 원천)
build_chroma.py       docs/*.md → chroma_db/ 적재           eval/       평가셋·실행·LLM 심사·안전 판정
```
저장소: `app.sqlite`(프로필·스케줄 버전·후기) / `store.sqlite`(장기 기억) / `checkpoints.sqlite`(그래프 상태) / `chroma_db/`(RAG). 모두 git에서 제외됩니다.

## 3. 설치 (Windows PowerShell)
1. Python 3.14로 가상환경을 만들고 패키지를 설치합니다.
   ```powershell
   py -3.14 -m venv .venv
   ```
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. 프로젝트 루트에 `.env`를 만들고 직접 값을 넣습니다 (git에 올리지 않습니다).
   ```
   AWS_ACCESS_KEY_ID=...
   AWS_SECRET_ACCESS_KEY=...
   AWS_DEFAULT_REGION=us-east-1
   TAVILY_API_KEY=...        # 선택. 없으면 행사 검색은 ddgs(DuckDuckGo 등)로만 동작
   ```
3. 한글 출력 설정 후 자격 증명·Bedrock 연결을 확인하고 RAG 문서를 적재합니다.
   ```powershell
   $env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
   ```
   ```powershell
   .\.venv\Scripts\python.exe check_env.py
   ```
   ```powershell
   .\.venv\Scripts\python.exe -W ignore build_chroma.py
   ```

## 4. 실행
```powershell
.\.venv\Scripts\python.exe -W ignore -m streamlit run app.py
```
브라우저에서 `http://localhost:8501`을 엽니다. 주말 2일 생성은 보통 1~2분 걸립니다. 방학 기간은 주간 테마 계획 뒤 1주차를 상세화하므로 더 걸립니다.
- 속도 개선(2026-12-10): 일정 편성 담당은 활동 배치만 쓰고 제목·출처·부모 가이드·고정 일과는 코드가 활동 카드에서 채웁니다. 핵심 문항 기준 문항당 155~269초 → 67~107초.

## 5. 시연 순서 (SERVICE.md 3-1 합격 1)
1. 왼쪽에서 가족 설정과 아이 2명(예: 3세, 8세) 프로필 저장
2. '스케줄 만들기'에서 주말 2일 생성 → '결과·수정·승인'에서 날씨·발달 태그·근거·부모 가이드·형제 역할 확인
3. '코치에게 수정 요청'에 예: "일요일 오후 요가 대신 소금 반죽 놀이로 바꿔줘" → 변경안 수락
4. '승인' → 확정본 저장
5. '후기 기록'에서 '좋아함' 1개, '싫어함' 1개 저장
6. 같은 주말 다시 생성 → 싫어한 활동 제외와 "지난 후기 반영" 문구 확인
7. 방학 4주 기간으로 생성 → 주간 테마 카드 확인 → 다른 주 "이 주 상세화"

## 6. 평가 (SERVICE.md 3-1 합격 2)
```powershell
.\.venv\Scripts\python.exe -W ignore -m eval.run_eval
```
- 기본은 핵심 17문항(약 1시간, 실제 Bedrock·Tavily 호출)이고, `--all`(50문항), `--only q16,q39`, `--merge 결과.json`(끝난 문항 건너뜀), `--report-only 결과.json`을 쓸 수 있습니다.
- 안전 문항은 규칙으로, 나머지는 Sonnet 4.5 심사(4개 항목 × 5점)로 채점합니다. 결과와 한글 리포트는 `eval/reports/`(git 제외)에 저장됩니다.
- 합격 기준: 안전 외 평균 18/20 이상, 안전 문항 100% 통과. 2026-12-10 결과: 안전 외 평균 19.29/20, 안전 3/3 (낮은 4문항은 개선 후 재실행 결과를 합침). 속도 개선 뒤 5문항 재실행: 평균 18.40/20.

## 7. LLM 없이 도는 점검
```powershell
.\.venv\Scripts\python.exe -W ignore -m agents.graph cite
```
```powershell
.\.venv\Scripts\python.exe -W ignore -m agents.graph hitl
```
```powershell
.\.venv\Scripts\python.exe -W ignore -m eval.cases
```
모듈마다 `python -m 모듈` 단독 실행 시나리오가 있습니다 (실제 API를 부르는 모듈은 CLAUDE.md 참고).
