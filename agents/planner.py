# agents/planner.py - 8일 이상 기간의 주간 테마 계획 (Plan-and-Execute의 계획·재계획 단계)
"""day7 plan_and_execute.py의 Plan/Replan 구조화 출력을 주간 테마 계획으로 바꿨습니다.
주차 나누기는 LLM이 아니라 날짜 계산으로 하고, LLM은 주차별 테마·영역·대표 활동만 정합니다.
실행 단계(선택한 주 상세화)는 agents/graph.py가 Supervisor로 그 주만 시간표를 만듭니다."""
from datetime import date, timedelta
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from common import make_llm
from config import DOMAINS
from schedule import WeeklyTheme

load_dotenv()


# ---------- 1) 주차 나누기 ----------
def split_weeks(period_start: str, period_end: str) -> list[tuple[int, str, str]]:
    """시작일부터 7일씩 끊은 (주차, 시작일, 종료일) 목록. 마지막 주는 7일보다 짧을 수 있습니다."""
    start, end = date.fromisoformat(period_start), date.fromisoformat(period_end)
    weeks, n, cur = [], 1, start
    while cur <= end:
        last = min(cur + timedelta(days=6), end)
        weeks.append((n, cur.isoformat(), last.isoformat()))
        n, cur = n + 1, last + timedelta(days=1)
    return weeks


# ---------- 2) 계획 (Plan) ----------
class WeekTheme(BaseModel):
    week: int = Field(description="주차 번호 (1부터)")
    theme: str = Field(description="그 주의 테마 한 구절 (예: '겨울 자연 관찰 주간')")
    focus_domains: list[str] = Field(description=f"집중 발달 영역 1~2개 ({', '.join(DOMAINS)} 중)")
    highlights: list[str] = Field(description="대표 활동 2~3개 (활동 카드 이름 또는 행사 종류)")


class WeeklyPlan(BaseModel):
    weeks: list[WeekTheme] = Field(description="주차 순서대로 모든 주의 테마")


def _guide_text(children_ctx: list[dict]) -> str:
    """가장 어린 아이 기준 발달 가이드·교과 연계 근거 몇 개 (테마가 연령에 맞게)."""
    from rag import search, format_docs
    youngest = min(c["age"] for c in children_ctx)
    docs = search("연령별 발달 특징과 방학 활동 영역", youngest_age=youngest,
                  doc_types=["dev_guide", "curriculum"], k=3)
    return format_docs(docs)


def make_weekly_plan(request: str, period_start: str, period_end: str, children_ctx: list[dict],
                     memory_text: str = "저장된 후기 없음", llm=None) -> list[WeeklyTheme]:
    """주차별 테마 계획을 세웁니다. 아직 일별 시간표는 만들지 않습니다(detailed=False)."""
    weeks = split_weeks(period_start, period_end)
    kids = ", ".join(f"{c['child_id']} {c['age_label']}(관심사 {', '.join(c['interests']) or '없음'}, "
                     f"목표 {', '.join(c['goal_domains']) or '없음'})" for c in children_ctx)
    planner = (llm or make_llm()).with_structured_output(WeeklyPlan)
    plan = planner.invoke(
        "너는 방학 계획 담당이다. 아래 기간을 주차별 테마로 나눠 계획하라.\n"
        "- 주마다 테마 하나, 집중 발달 영역 1~2개, 대표 활동 2~3개를 정한다.\n"
        "- 아이들의 목표 영역이 기간 전체에 고르게 돌아가게 하고, 같은 테마를 반복하지 않는다.\n"
        "- 부모 요청과 지난 후기(좋아한 활동 우선, 싫어한 활동 제외)를 반영한다.\n"
        "- 근거 자료에 맞지 않는 연령의 활동은 넣지 않는다.\n\n"
        f"[주차] " + " / ".join(f"{n}주차 {s}~{e}" for n, s, e in weeks) + "\n"
        f"[아이] {kids}\n[부모 요청] {request or '없음'}\n[지난 후기]\n{memory_text}\n"
        f"[근거 자료]\n{_guide_text(children_ctx)}"
    )
    by_week = {w.week: w for w in plan.weeks}
    out = []
    for n, s, e in weeks:
        w = by_week.get(n)
        # LLM이 주차를 빠뜨리면 빈 테마로 채워 주차 수가 항상 기간과 맞게 합니다
        out.append(WeeklyTheme(week=n, start=s, end=e, theme=w.theme if w else f"{n}주차 자유 주간",
                               focus_domains=[d for d in (w.focus_domains if w else []) if d in DOMAINS],
                               highlights=w.highlights if w else []))
    print(f"[planner] 주간 테마 {len(out)}주")
    return out


# ---------- 3) 재계획 (Replan) ----------
class Replan(BaseModel):
    """남은 주의 테마를 유지할지 바꿀지 결정한다."""
    action: Literal["continue", "revise"] = Field(description="continue=남은 테마 유지, revise=남은 테마 수정")
    revised: list[WeekTheme] = Field(default_factory=list, description="revise일 때 바뀐 주의 새 테마")
    reason: str = Field(description="판단 근거 한 문장")


def replan_weeks(plan: list[WeeklyTheme], detailed_week: int, week_summary: str,
                 memory_text: str = "저장된 후기 없음", llm=None) -> tuple[list[WeeklyTheme], str]:
    """한 주를 상세화한 뒤 남은 주 테마를 점검합니다. (새 계획, 판단 근거)를 돌려줍니다."""
    remaining = [w for w in plan if w.week > detailed_week and not w.detailed]
    if not remaining:
        return plan, "남은 주 없음"
    decision = (llm or make_llm()).with_structured_output(Replan).invoke(
        f"{detailed_week}주차를 상세화했다. 결과 요약: {week_summary}\n"
        f"[지난 후기]\n{memory_text}\n"
        "[남은 주 테마]\n" + "\n".join(f"- {w.week}주차: {w.theme} ({', '.join(w.focus_domains)})" for w in remaining)
        + "\n\n판단하세요.\n- 남은 테마가 여전히 적절하면 continue\n"
          "- 상세화 결과와 테마가 겹치거나, 후기상 아이가 싫어한 활동이 대표 활동에 있으면 revise (바뀐 주만 제시)"
    )
    print(f"[replan] {decision.action} - {decision.reason}")
    if decision.action == "revise":
        new = {w.week: w for w in decision.revised}
        plan = [w.model_copy(update={"theme": new[w.week].theme,
                                     "focus_domains": [d for d in new[w.week].focus_domains if d in DOMAINS],
                                     "highlights": new[w.week].highlights})
                if w.week in new and not w.detailed else w for w in plan]
    return plan, decision.reason


if __name__ == "__main__":
    from profiles import child_context

    print("주차 나누기 (4주):", split_weeks("2027-01-04", "2027-01-31"))
    print("주차 나누기 (10일):", split_weeks("2027-01-04", "2027-01-13"))
    # 교육용 더미 데이터: 5세·8세 형제의 4주 겨울방학
    kids = [child_context({"id": "child_demo5", "name": "김하늘", "birth_ym": "2021-06", "interests": ["공룡", "그리기"],
                           "goal_domains": ["의사소통", "예술경험"], "routine": None}, date(2027, 1, 4)),
            child_context({"id": "child_demo8", "name": "김바다", "birth_ym": "2018-03", "interests": ["과학"],
                           "goal_domains": ["자연탐구"], "routine": None}, date(2027, 1, 4))]
    plan = make_weekly_plan("겨울방학 4주, 주 1회는 외출하고 싶어", "2027-01-04", "2027-01-31", kids)
    for w in plan:
        print(f"  {w.week}주차 {w.start}~{w.end}: {w.theme} | {w.focus_domains} | {w.highlights}")
    plan, reason = replan_weeks(plan, 1, "1주차는 겨울 자연 관찰과 과학관 방문으로 채움")
    print("재계획 후 2주차:", plan[1].theme)
