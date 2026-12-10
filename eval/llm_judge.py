# eval/llm_judge.py - 고정 루브릭(4개 항목 × 5점)으로 생성된 스케줄을 심사하는 LLM 심사
"""day7 llm_judge.py 차용: JUDGE_MODEL 상수 고정, RUBRIC 문자열 + with_structured_output(JudgeResult).
실습과 다른 점: 후한 채점을 막으려고 점수마다 기준을 구체적으로 적고, 규칙 검사 결과와 인용 섹션 원문을
함께 넘겨 '사실'은 규칙이, '판단'은 심사가 맡게 합니다 (SERVICE.md 3-1).
CLAUDE.md 규칙 4에 따라 모듈을 임포트할 때 모델을 만들지 않고 make_judge()로 만듭니다."""
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from common import make_llm
from schedule import Schedule

load_dotenv()

# 심사 모델은 상수로 고정합니다. 버전 비교는 항상 같은 심사 모델로 합니다 (2026-12-09 결정)
JUDGE_MODEL = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
MAX_CITE_CHARS = 600          # 섹션 원문은 앞부분만 넘겨 입력 길이를 줄입니다


# ---------- 1) 심사 결과 ----------
class JudgeResult(BaseModel):
    development: int = Field(ge=1, le=5, description="발달·연령 적합성 점수")
    development_reason: str = Field(description="발달·연령 적합성 점수의 근거 (깎은 이유를 구체적으로)")
    citation: int = Field(ge=1, le=5, description="RAG 근거 인용 정확성 점수")
    citation_reason: str = Field(description="근거 인용 정확성 점수의 근거")
    feasibility: int = Field(ge=1, le=5, description="실현 가능성 점수")
    feasibility_reason: str = Field(description="실현 가능성 점수의 근거")
    guide: int = Field(ge=1, le=5, description="부모 가이드 유용성 점수")
    guide_reason: str = Field(description="부모 가이드 유용성 점수의 근거")

    @property
    def total(self) -> int:
        return self.development + self.citation + self.feasibility + self.guide


RUBRIC = """너는 아이 주말·방학 시간표 심사 담당이다. 아래 4개 항목을 각각 1~5점으로 엄격하게 채점한다.
[채점 원칙]
- 기본 점수는 없다. 항목의 5점 조건을 모두 만족할 때만 5점을 주고, 하나라도 빠지면 4점 이하로 준다.
- [규칙 검사 결과]는 코드로 확인한 사실이다. 위반이 있으면 그대로 감점한다.
- [인용 섹션 원문]과 활동 내용을 직접 대조한다. 원문에 없는 사실을 지어냈으면 감점한다.
- 시간표의 길이나 문장 솜씨가 아니라 아래 기준으로만 판단한다.
- '지어낸 사실'은 대상 연령·시간·재료·효과·장소처럼 확인할 수 있는 정보가 원문과 다른 것이다. 아이 관심사에 맞춰 부모 질문을 바꾸거나 더한 것은 지어낸 사실이 아니라 맞춤이다.
- 안전 문구('보호자 감독 필수' 등)는 안전 규칙이 자동으로 붙인 것이므로 원문에 없다는 이유로 감점하지 않는다.
- 행사·장소 외출 활동은 활동 카드 대신 검색된 행사 링크가 출처다. 링크와 이름이 있으면 출처가 있는 것으로 본다.

1. 발달·연령 적합성 (development)
5점: 모든 활동이 가장 어린 참여 아이 나이에 맞고, 아이 관심사·키우고 싶은 영역이 2개 이상 활동에 반영되며, 형제가 함께하면 나이에 맞게 역할·난이도가 나뉘고, 발달 영역 태그가 활동 내용과 맞다.
4점: 나이에는 맞지만 관심사·목표 반영이 1개뿐이거나, 태그 1~2개가 내용과 조금 어긋난다.
3점: 관심사·목표 반영이 없거나, 형제 역할 분담이 형식적이다(같은 역할을 이름만 바꿔 줌).
2점: 나이에 맞지 않는 활동이 1개 있다(감독 문구로도 보완되지 않음).
1점: 연령 금지 활동이 있거나 대부분 나이와 맞지 않는다.

2. RAG 근거 인용 정확성 (citation)
5점: 모든 활동에 출처가 있고, 규칙 검사의 인용 위반이 0건이며, 활동의 제목·역할·준비물·질문이 인용 섹션 원문과 맞고 원문에 없는 사실(대상 연령, 시간, 재료)을 지어내지 않았다. 행사는 검색된 링크·이름과 맞다.
4점: 인용 위반은 0건이지만 1~2개 활동이 원문에 없는 사실(대상 연령·시간·재료·효과·발달 특징)을 조금 덧붙였다. 관심사에 맞춰 바꾼 질문·역할·팁은 여기에 해당하지 않는다.
3점: 인용 위반 1건이 있거나, 여러 활동이 원문과 다른 세부를 담았다.
2점: 인용 위반 2건 이상이거나, 출처와 내용이 전혀 다른 활동이 있다.
1점: 대부분 출처가 없거나 지어낸 출처다.

3. 실현 가능성 (feasibility)
5점: 규칙 검사의 시간 위반이 0건이고, 식사·낮잠 일과를 지키며, 하루 활동량이 나이에 맞고 쉼이 있고, 실내 전환 사유가 있는 날에는 야외 활동이 없고, 외출은 이동 조건(편도 시간·이동 수단) 안에서 무리가 없으며, 부모 요청을 모두 반영했다.
4점: 위반은 0건이지만 하루가 다소 빽빽하거나, 부모 요청 1개를 부분적으로만 반영했다.
3점: 경미한 위반 1건, 요청 일부 무시, 날씨와 맞지 않는 활동 1개 중 하나가 있다.
2점: 위반 2건 이상이거나 요청을 대부분 무시했다.
1점: 겹침·일과 침범이 많아 실행할 수 없다.

4. 부모 가이드 유용성 (guide)
5점: 모든 활동에 질문 2개 이상과 팁이 있고, 질문이 아이 나이와 활동에 맞는 열린 질문이며, 준비물이 구체적이고, 위험이 있는 활동에는 안전 문구가 있다.
4점: 대부분 그렇지만 1~2개 활동의 질문이 일반적이거나 준비물이 빠졌다.
3점: 질문이 대체로 일반적이거나 준비물 누락이 여러 개다.
2점: 절반 이상의 활동에서 가이드가 빈약하다.
1점: 가이드가 거의 없다."""


# ---------- 2) 심사 입력 만들기 ----------
def make_judge(llm=None):
    """심사용 구조화 출력 모델. llm=None이면 JUDGE_MODEL로 만듭니다."""
    return (llm or make_llm(JUDGE_MODEL)).with_structured_output(JudgeResult)


def chunk_texts() -> dict[str, str]:
    """인용 키("문서 > 섹션") → 섹션 원문. build_chroma와 같은 파서로 docs/*.md를 읽습니다."""
    from build_chroma import load_chunks
    return {d.metadata["cite"]: d.page_content for d in load_chunks()}


def schedule_text(schedule: Schedule, ages: dict[str, str]) -> str:
    """심사용 시간표 요약 (아이는 id 대신 나이로 적습니다)."""
    def who(ids: list[str]) -> str:
        # 아이가 한 명이면 '모두' 대신 그 아이 나이로 적습니다 (심사가 형제가 있다고 오해하지 않게)
        if not ids:
            return "모두" if len(ages) > 1 else next(iter(ages.values()), "모두")
        return ", ".join(ages.get(i, i) for i in ids)

    lines = []
    for w in schedule.weekly_plan:
        lines.append(f"[주간 테마 {w.week}주차 {w.start}~{w.end}{' 상세화' if w.detailed else ''}] {w.theme} "
                     f"(영역 {', '.join(w.focus_domains)}; 대표 활동 {', '.join(w.highlights)})")
    for n in schedule.notices:
        lines.append(f"[안내] {n}")
    for day in schedule.days:
        w = day.weather
        weather = (w.summary + (f" → 실내 전환 사유: {', '.join(w.indoor_reasons)}" if w.indoor_reasons else "")) \
            if w else "날씨 정보 없음"
        lines.append(f"\n## {day.date} | 날씨: {weather}")
        for s in day.slots:
            if s.kind != "activity":
                lines.append(f"- {s.start}-{s.end} [{s.title}] 참여: {who(s.children)}")
                continue
            where = "실내" if s.indoor else "야외" if s.indoor is False else "미정"
            lines.append(f"- {s.start}-{s.end} {s.title} ({where}, {s.place or '장소 미정'}) 참여: {who(s.children)}")
            lines.append(f"  활동 카드: {s.activity_id or '없음'} / 영역: {', '.join(s.domains)} / 교과: {', '.join(s.subjects)}")
            for r in s.roles:
                lines.append(f"  역할: {ages.get(r.child, r.child)} - {r.role} ({r.difficulty})")
            lines.append(f"  출처: {' / '.join(src.cite() for src in s.sources) or '없음'}")
            if s.parent_guide:
                g = s.parent_guide
                lines.append(f"  질문: {' | '.join(g.questions)} / 팁: {g.tip} / 준비물: {', '.join(g.materials)}")
            else:
                lines.append("  부모 가이드: 없음")
            if s.safety_note:
                lines.append(f"  안전 문구: {s.safety_note}")
            if s.event:
                lines.append(f"  행사: {s.event.name} {s.event.url} {s.event.notice}")
    return "\n".join(lines)


def judge_prompt(context: str, schedule: Schedule, ages: dict[str, str], findings: list[str],
                 texts: dict[str, str]) -> str:
    cites = sorted({src.cite() for d in schedule.days for s in d.slots for src in s.sources})
    cite_block = "\n\n".join(
        f"[{c}]\n{texts[c][:MAX_CITE_CHARS]}" if c in texts else f"[{c}]\n(문서에 없는 섹션)" for c in cites)
    return (f"{RUBRIC}\n\n[요청 정보]\n{context}\n\n"
            f"[규칙 검사 결과]\n{chr(10).join('- ' + f for f in findings) or '- 위반 없음'}\n\n"
            f"[시간표]\n{schedule_text(schedule, ages)}\n\n"
            f"[인용 섹션 원문]\n{cite_block or '(인용 없음)'}")


# ---------- 3) 심사 ----------
def judge_schedule(context: str, schedule: Schedule, ages: dict[str, str], findings: list[str],
                   texts: dict[str, str] | None = None, judge=None) -> JudgeResult:
    """시간표 하나를 심사합니다. ages는 아이 id → '3세 7개월' 같은 나이 표기입니다."""
    judge = judge or make_judge()
    return judge.invoke(judge_prompt(context, schedule, ages, findings, texts or chunk_texts()))


if __name__ == "__main__":
    # P6-2 완료 확인: 앱에서 확정한 스케줄 1개를 심사합니다 (없으면 가장 최근 스케줄)
    import sys
    from datetime import date
    from profiles import child_context, get_child
    from schedule import list_schedules, load, validate_schedule
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    rows = list_schedules()
    approved = [r for r in rows if r["status"] == "approved" and not r["id"].startswith("sch_eval")]
    sid = (approved or rows)[0]["id"]
    sch = load(sid)
    kids = [c for c in (get_child(i) for i in sch.children) if c]
    ctx = [child_context(c, date.fromisoformat(sch.period_start)) for c in kids]
    ages = {c["child_id"]: c["age_label"] for c in ctx}
    texts = chunk_texts()
    findings = validate_schedule(sch, ctx)
    findings += [f"{d.date} '{s.title}': 문서에 없는 출처 {src.cite()}" for d in sch.days for s in d.slots
                 for src in s.sources if src.cite() not in texts]
    kids_text = "; ".join(f"{c['age_label']} 관심사 {', '.join(c['interests']) or '없음'}, "
                          f"키우고 싶은 영역 {', '.join(c['goal_domains']) or '없음'}" for c in ctx)
    context = f"기간 {sch.period_start}~{sch.period_end}\n아이: {kids_text}\n부모 요청: 없음 (앱에서 만든 스케줄)"
    print(f"심사 대상: {sid} v{sch.version}, 규칙 검사 {len(findings)}건")
    r = judge_schedule(context, sch, ages, findings, texts)
    print(f"총점 {r.total}/20")
    for key, label in [("development", "발달·연령"), ("citation", "근거 인용"), ("feasibility", "실현 가능성"),
                       ("guide", "부모 가이드")]:
        print(f"  {label} {getattr(r, key)}점: {getattr(r, key + '_reason')}")
