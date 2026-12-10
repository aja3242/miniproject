# agents/graph.py - 스케줄 생성 바깥 그래프: 입력 가드 → (주간 계획) → Supervisor → 스케줄 변환 → 규칙 검사 → HITL 승인
"""반드시 지켜야 하는 단계(가드레일, 규칙 검사·재생성, 승인)는 LLM 판단이 아니라 그래프 노드로 고정합니다.
day3 StateGraph, day5 hitl_flow.py(interrupt·Command·SqliteSaver), day7 long_term_memory.py(store) 차용."""
import json
import re
from contextlib import contextmanager
from typing import Annotated, TypedDict

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackManager
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from agents.composer import make_composer
from agents.context import request_context
from agents.planner import make_weekly_plan, replan_weeks
from agents.recorder import ToolRecorder
from agents.supervisor import make_supervisor, last_agent_text
from common import make_llm, get_text
from config import (CHECKPOINT_DB_PATH, STORE_DB_PATH, DETAIL_THRESHOLD_DAYS, MAX_REGEN_ATTEMPTS)
from memory import preferences, memory_prompt, memory_notes
from safety import input_guard, refusal_message, check_request_limits, check_schedule, enforce_schedule
from schedule import Schedule, WeeklyTheme, iter_dates, validate_schedule, save_new, save_version, load, approve, reject

load_dotenv()


# ---------- 1) State ----------
class GenState(TypedDict, total=False):
    messages: Annotated[list, add_messages]   # 화면 진행 표시와 거절 문구용
    request: str
    period_start: str
    period_end: str
    detail_week: int | None          # 8일 이상일 때 상세화할 주차 (없으면 1주차)
    base_schedule_id: str            # 이미 있는 장기 계획에 다른 주를 상세화할 때
    blocked: bool
    memory_text: str
    memory_notes: list[str]
    excluded_ids: list[str]
    weekly_plan: list[dict]
    work_start: str                  # 이번에 일별 시간표를 만들 구간
    work_end: str
    research_messages: list          # Supervisor 결과 메시지 (재생성 때 composer에 다시 넘김)
    draft_text: str                  # composer가 낸 시간표 JSON 텍스트
    allowed_cites: list[str]         # 이번 실행에서 실제 검색된 인용 키 (근거 인용 검증)
    event_urls: list[str]            # 실제 검색된 행사 링크
    search_failed: bool
    schedule: dict
    violations: list[str]
    attempts: int
    decision: dict


# ---------- 2) 공통 도움 함수 ----------
def _children_ctx(config: RunnableConfig) -> list[dict]:
    return config.get("configurable", {}).get("children", [])


def _with_recorder(config: RunnableConfig, rec: ToolRecorder, excluded_ids: list[str]) -> dict:
    """하위 그래프 호출 config: 부모 콜백(화면 진행 표시)은 유지하고 기록기를 더하며,
    후기에서 나온 제외 활동 id를 도구 설정에 넣습니다."""
    callbacks = config.get("callbacks")
    if isinstance(callbacks, BaseCallbackManager):
        callbacks = callbacks.copy()
        callbacks.add_handler(rec, inherit=True)
    else:
        callbacks = list(callbacks or []) + [rec]
    return {"configurable": {**config.get("configurable", {}), "excluded_ids": excluded_ids},
            "callbacks": callbacks, "recursion_limit": 80}


def extract_json(text: str) -> dict | None:
    """composer 답에서 ```json 코드 블록(없으면 가장 바깥 중괄호)을 꺼냅니다."""
    m = re.search(r"```json\s*(\{.*\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def check_citations(schedule: Schedule, allowed: set[str], event_urls: set[str]) -> list[str]:
    """근거 인용 검증: 활동마다 출처 1개 이상, 출처는 이번에 실제 검색된 섹션만, 행사 링크는 실제 검색된 것만."""
    errors = []
    for day in schedule.days:
        for s in day.slots:
            if s.kind != "activity":
                continue
            label = f"{day.date} '{s.title}'"
            if s.activity_id and not s.sources:
                errors.append(f"{label}: 근거 인용이 없습니다.")
            for src in s.sources:
                if src.cite() not in allowed:
                    errors.append(f"{label}: 검색 결과에 없는 출처입니다 ({src.cite()}).")
            if s.event and s.event.url not in event_urls:
                errors.append(f"{label}: 검색 결과에 없는 행사 링크입니다 ({s.event.url}).")
            if not s.domains or len(s.domains) > 3:
                errors.append(f"{label}: 발달 영역 태그는 1~3개여야 합니다.")
            if not s.parent_guide or len(s.parent_guide.questions) < 2 or not s.parent_guide.tip:
                errors.append(f"{label}: 부모 질문 2개 이상과 팁이 필요합니다.")
    return errors


# ---------- 3) 노드 ----------
def guard_node(state: GenState, config: RunnableConfig) -> dict:
    """입력 제한과 위험 요청·주입 검사. 걸리면 고정 거절 문구로 끝냅니다."""
    days = len(iter_dates(state["period_start"], state["period_end"]))
    limits = check_request_limits(days, len(_children_ctx(config)), state.get("request", ""))
    if limits:
        return {"blocked": True, "messages": [AIMessage(content="입력을 확인해 주세요: " + " ".join(limits))]}
    blocked, reason = input_guard(state.get("request", ""))
    if blocked:
        return {"blocked": True, "messages": [refusal_message(reason)]}
    return {"blocked": False}


def memory_node(state: GenState, config: RunnableConfig, *, store: BaseStore) -> dict:
    """장기 기억(후기)을 읽어 추천 반영 정보를 만듭니다 (노드 시그니처는 day7 long_term_memory.py 방식)."""
    prefs = preferences([c["child_id"] for c in _children_ctx(config)], store=store)
    return {"memory_text": memory_prompt(prefs), "memory_notes": memory_notes(prefs),
            "excluded_ids": prefs["excluded_ids"]}


def planner_node(state: GenState, config: RunnableConfig) -> dict:
    """8일 이상이면 주간 테마를 세우고 상세화할 주의 날짜 구간을 정합니다. 7일 이하면 기간 전체가 작업 구간입니다."""
    days = len(iter_dates(state["period_start"], state["period_end"]))
    if days <= DETAIL_THRESHOLD_DAYS:
        return {"weekly_plan": [], "work_start": state["period_start"], "work_end": state["period_end"]}
    week_no = state.get("detail_week") or 1
    base = load(state["base_schedule_id"]) if state.get("base_schedule_id") else None
    if base and base.weekly_plan:
        plan = base.weekly_plan
    else:
        plan = make_weekly_plan(state.get("request", ""), state["period_start"], state["period_end"],
                                _children_ctx(config), state.get("memory_text", ""))
    target = next(w for w in plan if w.week == week_no)
    return {"weekly_plan": [w.model_dump() for w in plan], "work_start": target.start, "work_end": target.end}


def research_node(state: GenState, config: RunnableConfig) -> dict:
    """Supervisor(장소·날씨 → 발달 코치 → 일정 편성)로 작업 구간의 시간표 초안을 만듭니다."""
    theme = ""
    for w in state.get("weekly_plan", []):
        if w["start"] == state["work_start"]:
            theme = f"{w['theme']} (집중 영역 {', '.join(w['focus_domains'])}, 대표 활동 {', '.join(w['highlights'])})"
    ctx = request_context(state.get("request", ""), state["work_start"], state["work_end"],
                          _children_ctx(config), config.get("configurable", {}).get("family"),
                          state.get("memory_text", "저장된 후기 없음"), theme)
    rec = ToolRecorder()
    result = make_supervisor("generate").invoke({"messages": [HumanMessage(ctx)]},
                                                _with_recorder(config, rec, state.get("excluded_ids", [])))
    # 재생성 때 composer가 볼 수 있게 요청 맥락과 앞 담당 보고를 텍스트로 남깁니다
    # (Supervisor 메시지 기록을 그대로 넘기면 composer가 코치 보고를 찾지 못한 사례가 있었음)
    reports = (f"{ctx}\n\n[장소·날씨 담당 보고]\n{last_agent_text(result['messages'], 'scout')}\n\n"
               f"[발달 코치 후보]\n{last_agent_text(result['messages'], 'coach')}")
    return {
        "research_messages": [reports],
        "draft_text": last_agent_text(result["messages"], "composer"),
        "allowed_cites": sorted(rec.cites),
        "event_urls": sorted(rec.event_urls),
        "search_failed": any("행사 검색 실패" in s or "행사 검색 차단" in s for s in rec.sources),
        "attempts": 0,
        "messages": [AIMessage(content="시간표 초안 작성 완료", name="supervisor")],
    }


def to_schedule_node(state: GenState, config: RunnableConfig) -> dict:
    """composer의 JSON을 Schedule로 바꾸고 날씨·후기 반영 문구·안내를 채웁니다.
    JSON이 깨졌으면 구조화 출력으로 한 번 더 변환합니다 (day7 with_structured_output)."""
    data = extract_json(state.get("draft_text", ""))
    try:
        draft = Schedule.model_validate(data) if data else None
    except Exception as e:
        print(f"[to_schedule] JSON 검증 실패, 구조화 출력으로 변환: {e}")
        draft = None
    if draft is None:
        draft = make_llm().with_structured_output(Schedule).invoke(
            "다음 시간표 초안을 Schedule 구조로 옮겨라. 내용을 바꾸거나 지어내지 말라.\n\n" + state.get("draft_text", ""))
    ids = [c["child_id"] for c in _children_ctx(config)]
    draft = draft.model_copy(update={"period_start": state["period_start"], "period_end": state["period_end"],
                                     "children": ids,
                                     "weekly_plan": [WeeklyTheme(**w) for w in state.get("weekly_plan", [])],
                                     "memory_used": state.get("memory_notes", [])})
    # 날씨는 LLM 보고가 아니라 API 결과를 그대로 붙입니다 (지어낸 수치 방지)
    from weather import weather_for_region, get_daily_weather
    cfg = config.get("configurable", {})
    dates = [d.date for d in draft.days]
    if cfg.get("lat") is not None:
        weather = get_daily_weather(cfg["lat"], cfg["lon"], dates)
    elif cfg.get("region"):
        weather = weather_for_region(cfg["region"], dates, cfg.get("private", []))
    else:
        weather = {}
    notices = []
    for d in draft.days:
        d.weather = weather.get(d.date)
        if d.weather is None or not d.weather.available:
            notices.append(f"{d.date}: 날씨 정보 없음 - 실내·야외 활동을 섞었습니다.")
    if state.get("search_failed"):
        notices.append("행사 검색 실패: 행사 정보 없이 활동 카드로만 계획했습니다.")
    draft.notices = list(dict.fromkeys(draft.notices + notices))
    return {"schedule": draft.model_dump()}


def rule_check_node(state: GenState, config: RunnableConfig) -> dict:
    """시간 규칙 + 안전 규칙 + 근거 인용 검증. 위반 사유 목록을 State에 남깁니다."""
    sch = Schedule.model_validate(state["schedule"])
    children = _children_ctx(config)
    ages = {c["child_id"]: c["age"] for c in children}
    errors = validate_schedule(sch, children)
    errors += [f"{v.day} '{v.title}': {v.reason}" for v in check_schedule(sch, ages)]
    errors += check_citations(sch, set(state.get("allowed_cites", [])), set(state.get("event_urls", [])))
    # 실내 전환 사유(비·폭염·한파·미세먼지)가 있는 날의 야외 활동은 위반입니다 (SERVICE.md 3.2)
    for d in sch.days:
        if d.weather and d.weather.indoor_reasons:
            for s in d.slots:
                if s.kind == "activity" and s.indoor is False:
                    errors.append(f"{d.date} '{s.title}': {', '.join(d.weather.indoor_reasons)}인 날에 야외 활동입니다.")
    # 날짜가 빠졌거나 활동이 하나도 없는 날도 위반입니다 (빈 시간표가 검사를 통과하지 않게)
    have = {d.date: d for d in sch.days}
    for day in iter_dates(state["work_start"], state["work_end"]):
        if day not in have or not any(s.kind == "activity" for s in have[day].slots):
            errors.append(f"{day}: 활동이 없습니다.")
    print(f"[rule_check] 위반 {len(errors)}건 (재생성 {state.get('attempts', 0)}회)")
    for e in errors[:8]:
        print(f"  - {e}")
    return {"violations": errors}


def fix_node(state: GenState, config: RunnableConfig) -> dict:
    """규칙 검사 실패 시 재생성: 조사·후보 고르기는 다시 하지 않고 composer에게 위반 사유를 주고 고치게 합니다."""
    rec = ToolRecorder()
    feedback = ("[규칙 검사 실패] 아래 사유를 고친 전체 시간표 JSON을 다시 내라. 출처는 코치 보고에 있는 것만 쓴다.\n"
                + "\n".join(f"- {v}" for v in state["violations"][:20])
                + f"\n[직전 시간표]\n{json.dumps(state['schedule'], ensure_ascii=False)}")
    result = make_composer().invoke({"messages": [HumanMessage(state["research_messages"][0] + "\n\n" + feedback)]},
                                    _with_recorder(config, rec, state.get("excluded_ids", [])))
    text = next((get_text(m) for m in reversed(result["messages"]) if getattr(m, "type", "") == "ai" and get_text(m)), "")
    return {"draft_text": text, "attempts": state.get("attempts", 0) + 1}


def enforce_node(state: GenState, config: RunnableConfig) -> dict:
    """재생성 뒤에도 남은 위반 슬롯은 빼고, 감독 문구·행사 확인 문구를 붙입니다 (안전 규칙은 최종 결과에 반드시 적용)."""
    sch = Schedule.model_validate(state["schedule"])
    ages = {c["child_id"]: c["age"] for c in _children_ctx(config)}
    sch, removed = enforce_schedule(sch, ages)
    bad = check_citations(sch, set(state.get("allowed_cites", [])), set(state.get("event_urls", [])))
    if bad:
        # 인용·가이드가 끝내 맞지 않는 활동도 뺍니다: 근거 없는 활동을 보여 주지 않기 위해
        titles = {b.split("'")[1] for b in bad if "'" in b}
        for d in sch.days:
            d.slots = [s for s in d.slots if not (s.kind == "activity" and s.title in titles)]
    if removed or bad:
        sch.notices.append(f"규칙 검사로 활동 {len(removed) + len(bad)}건을 뺐습니다. 수정 요청으로 다른 활동을 넣을 수 있습니다.")
    return {"schedule": sch.model_dump()}


def save_draft_node(state: GenState, config: RunnableConfig) -> dict:
    """초안을 버전으로 저장합니다. 장기 계획의 다른 주를 상세화한 경우 기존 스케줄에 날짜를 합쳐 새 버전으로 저장합니다."""
    sch = Schedule.model_validate(state["schedule"])
    if state.get("base_schedule_id"):
        base = load(state["base_schedule_id"])
        new_dates = {d.date for d in sch.days}
        base.days = sorted([d for d in base.days if d.date not in new_dates] + sch.days, key=lambda d: d.date)
        base.weekly_plan = [w.model_copy(update={"detailed": w.detailed or w.start in new_dates})
                            for w in base.weekly_plan]
        saved = save_version(base, "agent", f"{state.get('detail_week')}주차 상세화", status="draft")
    else:
        sch.weekly_plan = [w.model_copy(update={"detailed": w.start == state["work_start"]}) for w in sch.weekly_plan]
        saved = save_new(sch)
    return {"schedule": saved.model_dump()}


def human_gate(state: GenState) -> dict:
    """확정 직전에 멈추고 부모의 결정(승인·수정·거절)을 기다립니다 (day5 hitl_flow.py)."""
    sch = state["schedule"]
    answer = interrupt({
        "schedule_id": sch["schedule_id"],
        "version": sch["version"],
        "question": "승인(approve), 수정 계속(modify), 거절(reject) 중 선택하세요.",
    })
    decision = answer.get("decision", "modify")
    current = load(sch["schedule_id"])
    if decision == "approve":
        current = approve(current)
    elif decision == "reject":
        current = reject(current, answer.get("reason", ""))
    # modify: 초안 상태를 유지하고 화면의 대화 수정(P4-7)으로 이어집니다
    return {"decision": answer, "schedule": current.model_dump()}


# ---------- 4) 분기 ----------
def after_guard(state: GenState) -> str:
    return "end" if state.get("blocked") else "memory"


def after_rule_check(state: GenState) -> str:
    if not state.get("violations"):
        return "enforce"     # 통과해도 감독 문구·행사 문구 부착을 위해 거칩니다
    if state.get("attempts", 0) < MAX_REGEN_ATTEMPTS:
        return "fix"
    return "enforce"


# ---------- 5) 그래프 조립 ----------
def build_graph(checkpointer=None, store=None):
    builder = StateGraph(GenState)
    builder.add_node("input_guard", guard_node)
    builder.add_node("memory", memory_node)
    builder.add_node("planner", planner_node)
    builder.add_node("research_and_compose", research_node)
    builder.add_node("to_schedule", to_schedule_node)
    builder.add_node("rule_check", rule_check_node)
    builder.add_node("fix", fix_node)
    builder.add_node("enforce", enforce_node)
    builder.add_node("save_draft", save_draft_node)
    builder.add_node("human_gate", human_gate)

    builder.add_edge(START, "input_guard")
    builder.add_conditional_edges("input_guard", after_guard, {"end": END, "memory": "memory"})
    builder.add_edge("memory", "planner")
    builder.add_edge("planner", "research_and_compose")
    builder.add_edge("research_and_compose", "to_schedule")
    builder.add_edge("to_schedule", "rule_check")
    builder.add_conditional_edges("rule_check", after_rule_check, {"fix": "fix", "enforce": "enforce"})
    builder.add_edge("fix", "to_schedule")
    builder.add_edge("enforce", "save_draft")
    builder.add_edge("save_draft", "human_gate")
    builder.add_edge("human_gate", END)
    return builder.compile(checkpointer=checkpointer, store=store)


@contextmanager
def open_graph(checkpoint_path: str = CHECKPOINT_DB_PATH, store_path: str = STORE_DB_PATH):
    """체크포인트(SqliteSaver)와 장기 기억(SqliteStore)을 열고 그래프를 컴파일합니다."""
    from memory import open_store
    with SqliteSaver.from_conn_string(checkpoint_path) as checkpointer, open_store(store_path) as store:
        yield build_graph(checkpointer=checkpointer, store=store)


if __name__ == "__main__":
    import sys
    from datetime import date, timedelta
    from agents.context import make_run_config
    from db import init_db
    from langgraph.types import Command

    # 교육용 더미 데이터: 3세 아이와 주말 2일 (DB에 스케줄을 저장해야 해서 app.sqlite를 초기화만 합니다)
    init_db()
    kids = [{"id": "child_demo3", "name": "김하늘", "birth_ym": "2023-05", "interests": ["공룡", "그림"],
             "goal_domains": ["의사소통"], "routine": None}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 40, "preference": "상관없음"}
    sat = date.today() + timedelta(days=(5 - date.today().weekday()) % 7)
    mode = sys.argv[1] if len(sys.argv) > 1 else "weekend"
    if mode == "cite":
        # P4-5 완료 확인: LLM 없이 rule_check 노드에 가짜 출처·가짜 행사 링크가 든 스케줄을 넣어 봅니다
        from schedule import Day, Slot, Source, ParentGuide, Event, build_fixed_slots
        cfg = make_run_config(kids, family, "cite-check")
        ctx3 = cfg["configurable"]["children"]
        guide = ParentGuide(questions=["무엇이 보여?", "다음엔 뭘 할까?"], tip="천천히", materials=[])
        day = Day(date=sat.isoformat(), slots=build_fixed_slots(1, ctx3) + [
            Slot(slot_id="d1_s01", start="09:00", end="10:00", title="소금 반죽 놀이", activity_id="act_015", indoor=True,
                 domains=["예술경험"], sources=[Source(doc="활동 카드", section="act_015 소금 반죽 놀이")], parent_guide=guide),
            Slot(slot_id="d1_s02", start="10:30", end="11:30", title="우주 탐험 놀이", activity_id="act_015", indoor=True,
                 domains=["자연탐구"], sources=[Source(doc="활동 카드", section="act_099 우주 탐험 놀이")], parent_guide=guide),
            Slot(slot_id="d1_s03", start="15:30", end="16:30", title="가짜 축제", indoor=True, domains=["사회관계"],
                 event=Event(url="https://fake.example.com/festival"), parent_guide=guide),
        ])
        sch = Schedule(period_start=day.date, period_end=day.date, children=["child_demo3"], days=[day])
        out = rule_check_node({"schedule": sch.model_dump(), "work_start": day.date, "work_end": day.date,
                               "allowed_cites": ["활동 카드 > act_015 소금 반죽 놀이"], "event_urls": []}, cfg)
        print("가짜 출처가 걸렸는가:", any("act_099" in v for v in out["violations"]))
        print("가짜 행사 링크가 걸렸는가:", any("fake.example.com" in v for v in out["violations"]))
        print("실제 출처는 통과했는가:", not any("act_015 소금" in v for v in out["violations"]))
        sys.exit(0)
    if mode == "hitl":
        # P4-6 완료 확인: 저장된 초안을 human_gate 직전에 놓고(update_state) 승인·수정·거절로 재개합니다.
        # 멈춘 뒤 그래프를 닫았다 다시 열어 재개해 체크포인트(SqliteSaver)가 남는지도 봅니다.
        from schedule import Day, list_versions
        cfg_base = make_run_config(kids, family, "hitl")
        for answer in [{"decision": "approve"}, {"decision": "modify"},
                       {"decision": "reject", "reason": "이번 주는 일정이 바뀜"}]:
            draft = save_new(Schedule(period_start=sat.isoformat(), period_end=sat.isoformat(),
                                      children=["child_demo3"], days=[Day(date=sat.isoformat())]))
            cfg = {**cfg_base, "configurable": {**cfg_base["configurable"],
                                                "thread_id": f"hitl-{answer['decision']}-{draft.schedule_id}"}}
            with open_graph() as graph:
                graph.update_state(cfg, {"schedule": draft.model_dump()}, as_node="save_draft")
                graph.invoke(None, cfg)
                print(f"\n[{answer['decision']}] 승인 요청:", graph.get_state(cfg).tasks[0].interrupts[0].value)
            with open_graph() as graph:      # 앱을 다시 켠 상황
                result = graph.invoke(Command(resume=answer), cfg)
                print(f"  재개 후 상태: {result['schedule']['status']} v{result['schedule']['version']}, "
                      f"버전 기록 {[(v['version'], v['status'], v['reason']) for v in list_versions(draft.schedule_id)]}")
        sys.exit(0)
    if mode == "weekend":
        inputs = {"request": "일요일 오후는 집에서 쉬고 싶어", "period_start": sat.isoformat(),
                  "period_end": (sat + timedelta(days=1)).isoformat()}
    else:   # long: 4주 계획 + 2주차 상세화
        inputs = {"request": "겨울방학 4주, 주 1회는 외출", "period_start": "2027-01-04",
                  "period_end": "2027-01-31", "detail_week": 2}
    cfg = make_run_config(kids, family, f"graph-demo-{mode}-{date.today()}")
    with open_graph() as graph:
        graph.invoke(inputs, cfg)
        state = graph.get_state(cfg)
        sch = Schedule.model_validate(state.values["schedule"])
        print(f"\n멈춘 곳: {state.next}, 스케줄 {sch.schedule_id} v{sch.version} ({sch.status})")
        for w in sch.weekly_plan:
            print(f"  {w.week}주차 {w.start}~{w.end} 상세화={w.detailed}: {w.theme}")
        for d in sch.days:
            print(f"  [{d.date}] {d.weather.summary if d.weather else '-'}")
            for s in d.slots:
                if s.kind == "activity":
                    print(f"    {s.start}~{s.end} {s.title} | 영역 {s.domains} | 인용 {[x.cite() for x in s.sources]} | "
                          f"질문 {len(s.parent_guide.questions) if s.parent_guide else 0}개 | 안전 {s.safety_note or '-'}")
        print("  안내:", sch.notices, "| 위반 남음:", len(state.values.get("violations", [])))
