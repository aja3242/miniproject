# agents/context.py - 에이전트에 넘길 요청 맥락 문자열과 도구 실행 설정(configurable) 만들기
"""이름·생년월은 맥락 문자열에 넣지 않고 아이 id·나이만 씁니다 (SERVICE.md 3.8).
이름·생년월은 도구의 외부 요청 검사용으로만 configurable["private"]에 들어갑니다."""
import json
from datetime import date

from dotenv import load_dotenv

from config import DAY_START, DAY_END, TRAVEL_NOTICE
from profiles import child_context
from schedule import build_fixed_slots, iter_dates

load_dotenv()


# ---------- 1) 실행 설정 ----------
def make_run_config(children: list[dict], family: dict | None, thread_id: str,
                    excluded_ids: list[str] | None = None, on: date | None = None,
                    callbacks: list | None = None, recursion_limit: int = 60) -> dict:
    """그래프·에이전트 실행 config. children은 profiles.get_child() 원본(이름 포함) 목록입니다."""
    on = on or date.today()
    family = family or {}
    cfg = {
        "configurable": {
            "thread_id": thread_id,
            "children": [child_context(c, on) for c in children],
            "private": [{"name": c["name"], "birth_ym": c["birth_ym"]} for c in children],
            "family": {k: v for k, v in family.items() if k != "id"},   # 요청 맥락용 (지역·이동·선호)
            "region": family.get("region", ""),
            "lat": family.get("lat"),
            "lon": family.get("lon"),
            "excluded_ids": excluded_ids or [],
        },
        "recursion_limit": recursion_limit,
    }
    if callbacks:
        cfg["callbacks"] = callbacks
    return cfg


# ---------- 2) 요청 맥락 ----------
def fixed_slots_by_day(period_start: str, period_end: str, children_ctx: list[dict]) -> dict[str, list[dict]]:
    """날짜별 고정 일과 슬롯(식사·낮잠). 일정 편성 담당이 그대로 시간표에 넣습니다."""
    return {d: [s.model_dump(include={"slot_id", "start", "end", "kind", "fixed", "children", "title"})
                for s in build_fixed_slots(i, children_ctx)]
            for i, d in enumerate(iter_dates(period_start, period_end), start=1)}


def request_context(request: str, period_start: str, period_end: str, children_ctx: list[dict],
                    family: dict | None, memory_text: str = "저장된 후기 없음",
                    weekly_theme: str = "") -> str:
    """하위 에이전트가 공유하는 요청 맥락 (사람이 읽을 수 있는 한글 + 고정 슬롯 JSON)."""
    family = family or {}
    kids = "\n".join(
        f"- {c['child_id']}: {c['age_label']}(만 {c['age']}세), 관심사 {', '.join(c['interests']) or '없음'}, "
        f"키우고 싶은 영역 {', '.join(c['goal_domains']) or '없음'}"
        for c in children_ctx)
    travel = TRAVEL_NOTICE.format(minutes=family.get("max_travel_min", 30))
    lines = [
        f"[기간] {period_start} ~ {period_end} ({len(iter_dates(period_start, period_end))}일), "
        f"하루 시간 범위 {DAY_START}~{DAY_END}",
        f"[아이]\n{kids}",
        f"[가족] 지역 {family.get('region', '미설정')}, 이동 {family.get('transport', '미설정')}, "
        f"{travel}, 선호 {family.get('preference', '상관없음')}",
        f"[부모 요청] {request or '없음'}",
        f"[지난 후기]\n{memory_text}",
    ]
    if weekly_theme:
        lines.append(f"[이번 주 테마] {weekly_theme}")
    lines.append("[고정 일과 슬롯 (바꾸지 말고 그대로 넣을 것)]\n"
                 + json.dumps(fixed_slots_by_day(period_start, period_end, children_ctx), ensure_ascii=False))
    return "\n".join(lines)


if __name__ == "__main__":
    # 교육용 더미 데이터: 이름·생년월이 맥락 문자열에 들어가지 않는지 확인 (LLM 호출 없음)
    kids = [{"id": "c1", "name": "김바다", "birth_ym": "2018-03", "interests": ["레고"], "goal_domains": ["자연탐구"]},
            {"id": "c2", "name": "김하늘", "birth_ym": "2023-05", "interests": ["공룡"], "goal_domains": []}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 30, "preference": "실내"}
    cfg = make_run_config(kids, family, "demo", on=date(2026, 12, 10))
    ctx = request_context("주말에 미술 놀이", "2026-12-12", "2026-12-13",
                          cfg["configurable"]["children"], cfg["configurable"]["family"])
    print(ctx[:600], "...")
    leaked = [v for c in kids for v in (c["name"], c["birth_ym"]) if v in ctx]
    print("맥락에 개인정보:", leaked or "없음", "/ private 키:", cfg["configurable"]["private"])
