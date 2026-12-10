# app.py - 아이 주말·방학 스케줄 생성앱 Streamlit 화면 (SERVICE.md 3.11)
"""실습 레포(day1~day7)에는 Streamlit 화면 코드가 없어 Streamlit 기본 API로 직접 만듭니다
(Streamlit은 SERVICE.md 5장 근거로 추가한 패키지). 화면은 입력·표시만 맡고, 판단은 모두 기존 모듈이 합니다."""
import json
import re
import sys
import threading
import time
import uuid
from datetime import date, timedelta

import streamlit as st
from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.types import Command

from agents.context import make_run_config
from agents.editor import propose_patches
from agents.graph import open_graph
from config import (DAY_END, DAY_START, DISCLAIMER, DOMAINS, FORECAST_MAX_DAYS, MAX_EDIT_CHARS, MAX_REQUEST_CHARS,
                    MAX_REVIEW_MEMO_CHARS, REACTIONS, TRAVEL_NOTICE)
from db import init_db
from memory import list_reviews, memory_notes, preferences, save_review
from profiles import (age_at, age_label, default_routine, delete_child, get_child, get_family, list_children,
                      save_child, save_family)
from safety import check_request_limits
from schedule import (Day, Schedule, Slot, SlotPatch, accept_patch, approve, iter_dates, list_schedules,
                      list_versions, load, reject, reopen)

load_dotenv()

# 서버 콘솔이 UTF-8이 아니어도 한글 로그(print)가 깨지거나 예외를 내지 않게 합니다
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

TRANSPORTS = ["자가용", "대중교통", "도보"]
PREFERENCES = ["상관없음", "실내 선호", "야외 선호"]
TIME_RANGE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------- 1) 입력 변환 도우미 ----------
def ranges_to_text(ranges: list) -> str:
    """[["08:00", "08:30"], ...] → '08:00-08:30, ...' (일과 편집 칸 표시용)."""
    return ", ".join(f"{a}-{b}" for a, b in ranges)


def parse_ranges(text: str, label: str) -> tuple[list[list[str]], list[str]]:
    """'08:00-08:30, 12:00-12:30' → [["08:00", "08:30"], ...]. 형식이 틀리면 오류 문구를 돌려줍니다."""
    items = [t.strip() for t in text.split(",") if t.strip()]
    bad = [t for t in items if not TIME_RANGE.match(t) or t.split("-")[0] >= t.split("-")[1]]
    if bad:
        return [], [f"{label}: '{', '.join(bad)}' 형식이 틀렸습니다 (예: 12:00-12:30)."]
    return [t.split("-") for t in items], []


def check_birth_ym(birth_ym: str) -> list[str]:
    """생년월 형식과 0~10세 범위를 확인합니다 (SERVICE.md 3.1 대상 연령)."""
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", birth_ym):
        return ["생년월은 YYYY-MM 형식으로 써 주세요 (예: 2023-05)."]
    try:
        years, _ = age_at(birth_ym, date.today())
    except ValueError:
        return ["생년월이 오늘보다 늦습니다."]
    return [] if years <= 10 else ["0~10세 아이만 등록할 수 있습니다."]


def md(text: str) -> str:
    """Streamlit 마크다운에서 '~'가 두 번 나오면 취소선이 되므로 '1~42일' 같은 범위 표기를 이스케이프합니다."""
    return text.replace("~", "\\~")


def split_words(text: str) -> list[str]:
    return [w.strip() for w in text.split(",") if w.strip()]


# ---------- 2) 사이드바: 가족·아이 설정 ----------
def family_form() -> None:
    """가족 지역·이동 조건 (SERVICE.md 3.1). 지역은 생성할 때 Open-Meteo 지오코딩으로 좌표를 찾습니다."""
    fam = get_family() or {}
    with st.form("family_form"):
        region = st.text_input("집 지역 (시·구 단위)", fam.get("region", ""), placeholder="예: 성남시 분당구")
        transport = st.selectbox("이동 수단", TRANSPORTS,
                                 index=TRANSPORTS.index(fam["transport"]) if fam.get("transport") in TRANSPORTS else 0)
        max_travel = st.number_input("편도 최대 이동 시간(분)", 5, 180, int(fam.get("max_travel_min") or 30), step=5)
        pref = st.selectbox("실내·야외 선호", PREFERENCES,
                            index=PREFERENCES.index(fam["preference"]) if fam.get("preference") in PREFERENCES else 0)
        if st.form_submit_button("가족 설정 저장"):
            if not region.strip():
                st.error("집 지역을 입력해 주세요.")
            else:
                save_family(region.strip(), transport, int(max_travel), pref)
                st.success("저장했습니다.")


def child_form(child: dict | None) -> None:
    """아이 프로필 추가(child=None)·수정 폼. 기본 일과는 비워 두면 연령대 기본값이 들어갑니다."""
    # 추가 폼은 저장에 성공할 때마다 키를 바꿔 빈 칸으로 다시 그립니다 (오류 때는 입력값 유지)
    key = child["id"] if child else f"new{st.session_state.setdefault('new_child_form', 0)}"
    routine = (child or {}).get("routine") or {}
    # 폼 안의 체크박스는 제출 전까지 화면을 다시 그리지 않아, 일과 칸을 펼치는 체크박스는 폼 밖에 둡니다
    edit_routine = child is not None and st.checkbox("기본 일과 고치기", key=f"rt_{key}")
    with st.form(f"child_form_{key}"):
        name = st.text_input("이름 (화면 표시용, 외부로 보내지 않음)", (child or {}).get("name", ""), key=f"name_{key}")
        birth_ym = st.text_input("생년월 (YYYY-MM)", (child or {}).get("birth_ym", ""), key=f"birth_{key}")
        interests = st.text_input("관심사 (쉼표로 구분)", ", ".join((child or {}).get("interests", [])),
                                  key=f"int_{key}", placeholder="예: 공룡, 그림")
        goals = st.multiselect("키우고 싶은 발달 영역", DOMAINS, (child or {}).get("goal_domains", []), key=f"goal_{key}")
        if edit_routine:
            c1, c2 = st.columns(2)
            wake = c1.text_input("기상", routine.get("wake", "07:30"), key=f"wake_{key}")
            bedtime = c2.text_input("취침", routine.get("bedtime", "21:00"), key=f"bed_{key}")
            meals = st.text_input("식사 (시작-끝, 쉼표로 구분)", ranges_to_text(routine.get("meals", [])), key=f"meal_{key}")
            naps = st.text_input("낮잠 (없으면 비움)", ranges_to_text(routine.get("naps", [])), key=f"nap_{key}")
        if not st.form_submit_button("저장" if child else "아이 추가"):
            return
    errors = [] if name.strip() else ["이름을 입력해 주세요."]
    errors += check_birth_ym(birth_ym.strip())
    new_routine = routine or None
    if edit_routine:
        meal_list, e1 = parse_ranges(meals, "식사")
        nap_list, e2 = parse_ranges(naps, "낮잠")
        e3 = [] if HHMM.match(wake) and HHMM.match(bedtime) else ["기상·취침은 HH:MM 형식으로 써 주세요."]
        errors += e1 + e2 + e3
        new_routine = {**routine, "wake": wake, "bedtime": bedtime, "meals": meal_list, "naps": nap_list}
    if errors:
        for e in errors:
            st.error(e)
        return
    if child and not edit_routine and child.get("birth_ym") != birth_ym.strip():
        # 생년월이 바뀌면 연령대가 달라질 수 있어 일과를 새 기본값으로 바꿉니다
        new_routine = default_routine(age_at(birth_ym.strip(), date.today())[0])
    save_child(name.strip(), birth_ym.strip(), split_words(interests), goals, new_routine,
               child_id=child["id"] if child else None)
    if child is None:
        st.session_state["new_child_form"] += 1
    st.rerun()


def sidebar() -> None:
    with st.sidebar:
        st.header("가족·아이 설정")
        family_form()
        st.subheader("아이 프로필")
        for child in list_children():
            label = f"{child['name']} ({age_label(child['birth_ym'], date.today())})"
            with st.expander(label):
                child_form(child)
                r = child["routine"]
                st.caption(f"일과: 기상 {r.get('wake')} · 식사 {ranges_to_text(r.get('meals', []))} · "
                           f"낮잠 {ranges_to_text(r.get('naps', [])) or '없음'} · 취침 {r.get('bedtime')}")
                # 삭제는 후기까지 함께 지워 되돌릴 수 없으므로 한 번 더 확인합니다
                if st.checkbox("삭제 확인 (후기도 함께 지워짐)", key=f"del_ok_{child['id']}"):
                    if st.button("이 아이 삭제", key=f"del_{child['id']}", type="primary"):
                        delete_child(child["id"])
                        st.rerun()
        with st.expander("➕ 아이 추가", expanded=not list_children()):
            child_form(None)
        st.caption(f"하루 시간 범위 {DAY_START}~{DAY_END}")
        st.caption(DISCLAIMER)


# ---------- 3) 생성 실행과 진행 표시 ----------
NODE_LABELS = {
    "input_guard": "입력 확인", "memory": "지난 후기 읽기", "planner": "주간 테마 계획",
    "research_and_compose": "조사·활동 고르기·시간표 짜기", "to_schedule": "시간표 정리·날씨 붙이기",
    "rule_check": "규칙 검사(시간·안전·근거)", "fix": "규칙 위반 고쳐 다시 짜기", "enforce": "안전·안내 문구 붙이기",
    "save_draft": "초안 저장", "human_gate": "승인 처리", "failed": "시간표를 만들지 못함",
}
AGENT_LABELS = {"scout": "장소·날씨 담당", "coach": "발달·교육 코치", "composer": "일정 편성 담당"}
TOOL_LABELS = {
    "retrieve_activities": "활동 카드·발달 문서 검색", "get_weather": "날씨·미세먼지 조회",
    "search_events": "지역 행사 검색", "get_child_memory": "지난 후기 조회", "validate_timetable": "시간표 규칙 검사",
}


class ProgressHandler(BaseCallbackHandler):
    """하위 에이전트 위임과 도구 호출을 진행 기록에 쌓습니다 (day7 ToolRecorder와 같은 콜백 방식).
    도구는 다른 스레드에서 불릴 수 있어 화면에 직접 쓰지 않고 목록에만 넣습니다."""

    def __init__(self, events: list):
        self.events = events

    def on_tool_start(self, serialized, input_str, **kwargs):
        name = (serialized or {}).get("name", "")
        if name.startswith("transfer_to_"):
            agent = name[len("transfer_to_"):]
            self.events.append(("agent", f"{AGENT_LABELS.get(agent, agent)}에게 맡김"))
        elif name in TOOL_LABELS:
            self.events.append(("tool", TOOL_LABELS[name]))


def _graph_worker(inputs, cfg: dict, events: list, result: dict) -> None:
    """백그라운드 스레드: 그래프를 노드 단위(stream_mode='updates')로 실행하고 마지막 상태를 남깁니다.
    Streamlit 화면 갱신은 메인 스레드에서만 되므로, 그래프 실행만 스레드로 떼어 냅니다."""
    try:
        with open_graph() as graph:
            for update in graph.stream(inputs, cfg, stream_mode="updates"):
                for node in update:
                    if node in NODE_LABELS:
                        events.append(("node", f"{NODE_LABELS[node]} 끝"))
            state = graph.get_state(cfg)
            result["values"], result["next"] = state.values, state.next
    except Exception as e:
        # 외부 호출(Bedrock·검색) 실패 정책: 화면에 오류를 알리고 반쪽 결과는 쓰지 않습니다
        print(f"[app] 그래프 실행 실패: {e}")
        result["error"] = str(e)


def run_with_progress(inputs, children: list[dict], family: dict, label: str,
                      thread_id: str | None = None) -> dict:
    """그래프를 실행하며 진행 상태(단계·담당 에이전트·도구)를 화면에 보여 줍니다. 결과 dict를 돌려줍니다."""
    thread_id = thread_id or f"app-{uuid.uuid4().hex[:8]}"
    events, result = [], {"thread_id": thread_id}
    cfg = make_run_config(children, family, thread_id, callbacks=[ProgressHandler(events)])
    worker = threading.Thread(target=_graph_worker, args=(inputs, cfg, events, result), daemon=True)
    worker.start()
    shown, t0, last_text, last_tick = 0, time.time(), "시작", 0.0
    with st.status(label, expanded=True) as status:
        while worker.is_alive() or shown < len(events):
            while shown < len(events):
                kind, text = events[shown]
                shown += 1
                last_text = text
                st.write(("✅ " if kind == "node" else "👤 " if kind == "agent" else "🔧 ") + text)
                status.update(label=f"{label} · {text} ({int(time.time() - t0)}초)")
            # 새 사건이 없어도 5초마다 경과 시간을 갱신해 멈춘 것처럼 보이지 않게 합니다
            if time.time() - last_tick >= 5:
                last_tick = time.time()
                status.update(label=f"{label} · {last_text} ({int(last_tick - t0)}초)")
            time.sleep(0.5)
        if result.get("error"):
            status.update(label=f"오류로 멈췄습니다 ({int(time.time() - t0)}초)", state="error")
        else:
            status.update(label=f"끝났습니다 ({int(time.time() - t0)}초)", state="complete", expanded=False)
    return result


def remember_schedule(result: dict, request: str) -> str | None:
    """생성 결과를 화면 상태에 기록하고 안내합니다. 스케줄 id를 돌려줍니다 (차단·오류면 None)."""
    if result.get("error"):
        st.error(f"만드는 중 오류가 났습니다: {result['error'][:300]}")
        return None
    values = result.get("values", {})
    if values.get("blocked") or values.get("failed"):
        # 차단(가드레일)과 실패(활동이 하나도 없어 저장 안 함)는 스케줄 없이 안내만 합니다
        last = values.get("messages", [])[-1:]
        st.warning(last[0].content if last else "요청을 처리할 수 없습니다.")
        return None
    sid = values["schedule"]["schedule_id"]
    st.session_state["schedule_id"] = sid
    st.session_state.setdefault("threads", {})[sid] = result["thread_id"]
    st.session_state.setdefault("requests", {})[sid] = request
    return sid


def next_saturday() -> date:
    today = date.today()
    return today + timedelta(days=(5 - today.weekday()) % 7)


def make_tab() -> None:
    """스케줄 만들기: 기간·아이·자유 요청 입력 → 생성 (SERVICE.md 3.11)."""
    children, family = list_children(), get_family()
    if not children or not family:
        st.info("왼쪽에서 가족 설정과 아이 프로필을 먼저 저장해 주세요.")
        return
    sat = next_saturday()
    c1, c2 = st.columns(2)
    period = c1.date_input("기간 (시작일~종료일)", (sat, sat + timedelta(days=1)), min_value=date.today(),
                           format="YYYY-MM-DD")
    names = {c["id"]: f"{c['name']} ({age_label(c['birth_ym'], date.today())})" for c in children}
    picked = c2.multiselect("대상 아이", list(names), default=list(names)[:3], format_func=names.get)
    request = st.text_area("자유 요청", max_chars=MAX_REQUEST_CHARS, height=90,
                           placeholder="예: 토요일 오전은 과학관, 일요일은 집에서 쉬고 싶어")
    st.caption(md("기간 1~42일, 아이 1~3명. 8일 이상이면 주간 테마 계획을 먼저 만들고 1주차를 상세화합니다. "
                  "만드는 데 보통 2~4분 걸립니다."))
    if not st.button("스케줄 만들기", type="primary"):
        return
    if not isinstance(period, tuple) or len(period) != 2:
        st.error("시작일과 종료일을 모두 골라 주세요.")
        return
    start, end = period[0].isoformat(), period[1].isoformat()
    errors = check_request_limits(len(iter_dates(start, end)), len(picked), request)
    if errors:
        for e in errors:
            st.error(e)
        return
    kids = [get_child(cid) for cid in picked]
    result = run_with_progress({"request": request, "period_start": start, "period_end": end},
                               kids, family, "스케줄을 만드는 중")
    if remember_schedule(result, request):
        st.success("초안을 만들었습니다. '결과·수정·승인' 탭에서 확인하세요.")


# ---------- 4) 결과 보기 ----------
STATUS_LABELS = {"draft": "초안", "approved": "확정", "rejected": "거절"}
KIND_LABELS = {"activity": "활동", "meal": "식사", "nap": "낮잠", "rest": "쉼"}


def child_names() -> dict[str, str]:
    """아이 id → 이름 (화면 표시용, 지워진 아이는 id 그대로 보입니다)."""
    return {c["id"]: c["name"] for c in list_children()}


def weather_icon(w) -> str:
    code = w.code or 0
    if code in (71, 73, 75, 77, 85, 86):
        return "❄️"
    if code >= 51 or (w.precip_prob or 0) >= 60:
        return "🌧️"
    if code in (45, 48):
        return "🌫️"
    return "⛅" if code in (2, 3) else "☀️"


def weather_line(day: Day) -> str:
    """날짜별 날씨 한 줄. 예보가 없으면 '예보 범위 밖' 또는 '날씨 정보 없음'으로 표시합니다 (SERVICE.md 3.2)."""
    w = day.weather
    if w is None or not w.available:
        if (date.fromisoformat(day.date) - date.today()).days >= FORECAST_MAX_DAYS:
            return "❔ 날씨 정보 없음(예보 범위 밖) · 실내·야외를 섞어 계획"
        return "❔ 날씨 정보 없음 · 실내·야외를 섞어 계획"
    indoor = f" → 실내 전환: {', '.join(w.indoor_reasons)}" if w.indoor_reasons else ""
    return f"{weather_icon(w)} {w.summary}{indoor}"


def slot_rows(day: Day, names: dict[str, str]) -> list[dict]:
    return [{
        "시간": f"{s.start}–{s.end}",
        "종류": KIND_LABELS.get(s.kind, s.kind),
        "내용": s.title,
        "참여": "모두" if not s.children else ", ".join(names.get(c, c) for c in s.children),
        "실내/야외": "" if s.indoor is None else ("실내" if s.indoor else "야외"),
        "장소": s.place,
        "발달 영역": ", ".join(s.domains),
        "행사": "🔗" if s.event else "",
    } for s in day.slots]


def slot_detail(s: Slot, names: dict[str, str], travel_min: int) -> None:
    """활동 상세: 태그·역할·근거 인용·부모 가이드·안전 문구·행사 출처·이동 시간 안내 (SERVICE.md 3.3, 3.11)."""
    with st.expander(f"{s.start}–{s.end}  {s.title}"):
        tags = [f"`{t}`" for t in s.domains + s.subjects]
        if tags:
            st.markdown("발달 영역·교과: " + " ".join(tags))
        for r in s.roles:
            st.markdown(f"- **{names.get(r.child, r.child)}**: {r.role} ({r.difficulty})")
        if s.sources:
            st.caption("근거: " + " / ".join(src.cite() for src in s.sources))
        if s.parent_guide:
            g = s.parent_guide
            st.markdown("**부모가 건넬 질문**\n" + "\n".join(f"- {q}" for q in g.questions))
            if g.tip:
                st.markdown(f"**팁**: {g.tip}")
            if g.materials:
                st.markdown(f"**준비물**: {', '.join(g.materials)}")
        if s.safety_note:
            st.warning(s.safety_note)
        if s.event:
            st.markdown(f"행사 출처: [{s.event.name or s.event.url}]({s.event.url})")
            if s.event.notice:
                st.caption(s.event.notice)
        if s.event or (s.place and s.place != "집"):
            st.caption(TRAVEL_NOTICE.format(minutes=travel_min))


def schedule_children(sch: Schedule) -> list[dict]:
    """스케줄에 참여한 아이 프로필 원본 (지워진 아이는 빠집니다)."""
    return [c for c in (get_child(cid) for cid in sch.children) if c]


def weekly_cards(sch: Schedule, editable: bool) -> None:
    """8일 이상: 주간 테마 카드와 '이 주 상세화' 버튼 (SERVICE.md 3.2 Plan-and-Execute)."""
    st.markdown("#### 주간 테마 계획")
    cols = st.columns(min(len(sch.weekly_plan), 3))
    for i, w in enumerate(sch.weekly_plan):
        with cols[i % len(cols)].container(border=True):
            st.markdown(f"**{w.week}주차** {md(w.start)} ~ {md(w.end)}" + (" · ✅ 상세화됨" if w.detailed else ""))
            st.markdown(w.theme)
            st.caption(f"집중 영역: {', '.join(w.focus_domains)}")
            st.caption(f"대표 활동: {', '.join(w.highlights)}")
            if editable and not w.detailed and sch.status == "draft" and st.button("이 주 상세화", key=f"detail_{w.week}"):
                req = st.session_state.get("requests", {}).get(sch.schedule_id, "")
                result = run_with_progress(
                    {"request": req, "period_start": sch.period_start, "period_end": sch.period_end,
                     "detail_week": w.week, "base_schedule_id": sch.schedule_id},
                    schedule_children(sch), get_family() or {}, f"{w.week}주차를 상세화하는 중")
                if remember_schedule(result, req):
                    st.rerun()


def render_schedule(sch: Schedule, editable: bool, prefix: str = "result") -> None:
    """스케줄 한 버전을 그립니다: 머리말·안내·후기 반영·주간 카드·날짜별 표와 활동 상세.
    같은 스케줄을 여러 탭에서 그리므로 표에는 탭별 key(prefix)를 붙입니다."""
    names = child_names()
    travel = int((get_family() or {}).get("max_travel_min") or 30)
    kids = ", ".join(names.get(c, c) for c in sch.children)
    st.subheader(f"{md(sch.period_start)} ~ {md(sch.period_end)} · {kids}")
    st.caption(f"{sch.schedule_id} · v{sch.version} · {STATUS_LABELS.get(sch.status, sch.status)}")
    # 날짜별 '날씨 정보 없음' 안내는 날짜 줄에도 나오므로 한 줄로 묶습니다
    no_weather = [n for n in sch.notices if "날씨 정보 없음" in n]
    for n in sch.notices:
        if n not in no_weather:
            st.info(md(n))
    if no_weather:
        st.info(f"날씨 정보 없음 {len(no_weather)}일: 실내·야외 활동을 섞었습니다 (날짜별 줄 참고).")
    for m in sch.memory_used:
        st.success(md(m))   # 문구에 이미 '지난 후기 반영:'이 들어 있습니다
    if sch.weekly_plan:
        weekly_cards(sch, editable)
    for day in sch.days:
        st.markdown(f"#### {day.date} ({'월화수목금토일'[date.fromisoformat(day.date).weekday()]})")
        st.caption(md(weather_line(day)))
        st.dataframe(slot_rows(day, names), hide_index=True, width="stretch",
                     key=f"{prefix}_{sch.schedule_id}_v{sch.version}_{day.date}")
        for s in day.slots:
            if s.kind == "activity":
                slot_detail(s, names, travel)


def current_schedule() -> Schedule | None:
    sid = st.session_state.get("schedule_id")
    return load(sid) if sid else None


def flash(message: str) -> None:
    """다음 화면 갱신 뒤에 한 번 보여 줄 안내 (st.rerun 전에 남깁니다)."""
    st.session_state["flash"] = message


def result_tab() -> None:
    sch = current_schedule()
    if sch is None:
        st.info("아직 고른 스케줄이 없습니다. '스케줄 만들기'에서 만들거나 '지난 스케줄'에서 골라 주세요.")
        return
    if st.session_state.get("flash"):
        st.success(st.session_state.pop("flash"))
    render_schedule(sch, editable=True)
    st.divider()
    coach_chat(sch)
    st.divider()
    approval_area(sch)


# ---------- 5) 코치 대화창: 슬롯 변경안 (SERVICE.md 3.4) ----------
def children_ctx(sch: Schedule) -> list[dict]:
    """규칙 검사용 아이 정보(나이·일과, 이름 없음)."""
    return make_run_config(schedule_children(sch), get_family() or {}, "ctx")["configurable"]["children"]


def slot_summary(d: dict) -> str:
    if not d:
        return "(없음)"
    place = "실내" if d.get("indoor") else "야외" if d.get("indoor") is False else ""
    cites = " / ".join(f"{s['doc']} > {s['section']}" for s in d.get("sources", []))
    lines = [f"**{d['start']}–{d['end']} {d['title']}**", f"- {place} {d.get('place', '')}".rstrip(),
             f"- 영역: {', '.join(d.get('domains', [])) or '-'}"]
    if cites:
        lines.append(f"- 근거: {cites}")
    if d.get("event"):
        lines.append(f"- 행사: {d['event'].get('name') or d['event'].get('url')}")
    return "\n".join(lines)


def coach_chat(sch: Schedule) -> None:
    """수정 요청 → 변경안 전후 비교 → 수락/거절. 수락하면 새 버전으로 저장됩니다."""
    st.markdown("### 코치에게 수정 요청")
    if sch.status != "draft":
        st.caption("승인 전 초안에서만 수정할 수 있습니다. 확정본을 고치려면 아래 '다시 초안으로'를 눌러 주세요.")
        return
    sid = sch.schedule_id
    log = st.session_state.setdefault("chat", {}).setdefault(sid, [])
    pending = st.session_state.setdefault("patches", {}).setdefault(sid, [])
    for msg in log:
        with st.chat_message(msg["role"]):
            st.markdown(md(msg["text"]))
    names = child_names()
    for i, raw in enumerate(list(pending)):
        patch = SlotPatch.model_validate(raw)
        with st.container(border=True):
            st.markdown(f"**변경안 {i + 1}** · `{patch.slot_id}` · {md(patch.reason)}")
            c1, c2 = st.columns(2)
            c1.caption("변경 전")
            c1.markdown(md(slot_summary(patch.before)))
            c2.caption("변경 후")
            c2.markdown(md(slot_summary(patch.after.model_dump())))
            if patch.after.safety_note:
                c2.warning(patch.after.safety_note)
            b1, b2, _ = st.columns([1, 1, 4])
            if b1.button("수락", key=f"acc_{sid}_{i}", type="primary"):
                saved, errors = accept_patch(load(sid), patch, children_ctx(sch))
                pending.remove(raw)
                if errors:
                    # 무효 변경안(이미 바뀐 슬롯, 규칙 위반)은 저장하지 않고 이유를 알립니다
                    log.append({"role": "assistant", "text": f"변경안 {patch.slot_id}를 적용하지 못했습니다: {errors[0]}"})
                else:
                    log.append({"role": "assistant", "text": f"변경안 {patch.slot_id}를 반영해 v{saved.version}로 저장했습니다."})
                st.rerun()
            if b2.button("거절", key=f"rej_{sid}_{i}"):
                pending.remove(raw)
                log.append({"role": "assistant", "text": f"변경안 {patch.slot_id}를 버렸습니다."})
                st.rerun()
    with st.form(f"edit_form_{sid}", clear_on_submit=True):
        text = st.text_input("수정 요청", max_chars=MAX_EDIT_CHARS, placeholder="예: 일요일 오후는 실내로 바꿔줘")
        sent = st.form_submit_button("변경안 받기")
    if sent and text.strip():
        log.append({"role": "user", "text": text.strip()})
        cfg = make_run_config(schedule_children(sch), get_family() or {}, f"edit-{sid}-{uuid.uuid4().hex[:6]}")
        req = st.session_state.get("requests", {}).get(sid, "")
        with st.spinner("코치가 변경안을 만드는 중입니다 (1~3분)"):
            try:
                patches, notes = propose_patches(load(sid), text.strip(), cfg, req)
            except Exception as e:
                print(f"[app] 변경안 생성 실패: {e}")
                patches, notes = [], [f"변경안을 만드는 중 오류가 났습니다: {str(e)[:200]}"]
        pending.extend(p.model_dump() for p in patches)
        reply = f"변경안 {len(patches)}건을 만들었습니다." if patches else "적용할 수 있는 변경안이 없습니다."
        if notes:
            # 코치 설명은 여러 줄 문단일 수 있어 목록 대신 문단으로 붙입니다
            reply += "\n\n" + "\n\n".join(notes)
        log.append({"role": "assistant", "text": reply})
        st.rerun()


# ---------- 6) 승인 영역과 지난 스케줄 (SERVICE.md 3.5, 3.11) ----------
def decide(sch: Schedule, decision: str, reason: str = "") -> None:
    """승인·수정 계속·거절. 이번 화면에서 만든 그래프가 승인 대기(interrupt)면 Command(resume)로 재개하고,
    앱을 다시 켰거나 '수정 계속' 뒤처럼 그래프가 멈춰 있지 않으면 같은 상태 전환을 바로 저장합니다."""
    thread_id = st.session_state.get("threads", {}).get(sch.schedule_id)
    resumed = False
    if thread_id:
        cfg = make_run_config(schedule_children(sch), get_family() or {}, thread_id)
        with open_graph() as graph:
            if graph.get_state(cfg).next == ("human_gate",):
                graph.invoke(Command(resume={"decision": decision, "reason": reason}), cfg)
                resumed = True
    if not resumed and decision != "modify":
        current = load(sch.schedule_id)
        approve(current) if decision == "approve" else reject(current, reason)
    flash({"approve": "승인했습니다. 확정본으로 저장했습니다.", "reject": "거절했습니다. 버전 기록에는 남아 있습니다.",
           "modify": "초안을 유지합니다. 위 대화창으로 계속 고쳐 주세요."}[decision])
    st.rerun()


def approval_area(sch: Schedule) -> None:
    st.markdown("### 승인")
    if sch.status == "approved":
        st.success("확정된 스케줄입니다. '후기 기록' 탭에서 활동별 후기를 남길 수 있습니다.")
        if st.button("다시 초안으로", key=f"reopen_{sch.schedule_id}"):
            reopen(sch)
            flash("새 초안 버전을 만들었습니다. 수정 후 다시 승인해 주세요.")
            st.rerun()
        return
    if sch.status == "rejected":
        st.info("거절된 초안입니다. 버전 기록은 '지난 스케줄'에서 볼 수 있습니다.")
        return
    reason = st.text_input("거절 사유 (선택)", key=f"reason_{sch.schedule_id}")
    c1, c2, c3, _ = st.columns([1, 1, 1, 3])
    if c1.button("승인", type="primary", key=f"approve_{sch.schedule_id}"):
        decide(sch, "approve")
    if c2.button("수정 계속", key=f"modify_{sch.schedule_id}"):
        decide(sch, "modify")
    if c3.button("거절", key=f"reject_{sch.schedule_id}"):
        decide(sch, "reject", reason)


def history_tab() -> None:
    """지난 스케줄: 버전 목록, 버전별 보기(확정본 우선), 결과 탭에서 열기, '다시 초안으로'."""
    rows = list_schedules()
    if not rows:
        st.info("저장된 스케줄이 없습니다.")
        return
    names = child_names()

    def label(r: dict) -> str:
        kids = ", ".join(names.get(c, c) for c in json.loads(r["children"]))
        return (f"{r['period_start']} ~ {r['period_end']} · {kids} · "
                f"{STATUS_LABELS.get(r['status'], r['status'])} v{r['current_version']} ({r['id']})")

    sid = st.selectbox("스케줄", [r["id"] for r in rows], format_func=lambda i: label(next(r for r in rows if r["id"] == i)))
    versions = list_versions(sid)
    st.dataframe([{"버전": v["version"], "상태": STATUS_LABELS.get(v["status"], v["status"]),
                   "작성": "에이전트" if v["author"] == "agent" else "부모", "사유": v["reason"], "시각": v["created_at"]}
                  for v in versions], hide_index=True, width="stretch", key=f"versions_{sid}")
    approved = [v["version"] for v in versions if v["status"] == "approved"]
    numbers = [v["version"] for v in versions]
    default = numbers.index(approved[-1]) if approved else len(numbers) - 1
    ver = st.selectbox("볼 버전 (확정본이 있으면 마지막 확정본)", numbers, index=default,
                       format_func=lambda n: f"v{n}" + (" · 확정본" if n in approved else ""),
                       key=f"ver_{sid}_{len(numbers)}")  # 새 버전이 생기면 기본값(최신·확정본)으로 다시 고릅니다
    current = load(sid)
    c1, c2, _ = st.columns([2, 2, 3])
    # 결과 탭은 이 탭보다 먼저 그려지므로, 고른 스케줄을 바꾼 뒤에는 화면을 다시 그립니다
    if st.session_state.get("history_note"):
        st.success(st.session_state.pop("history_note"))
    if c1.button("결과·수정·승인 탭에서 열기", key=f"open_{sid}"):
        st.session_state["schedule_id"] = sid
        st.session_state["history_note"] = "열었습니다. '결과·수정·승인' 탭으로 가 주세요."
        st.rerun()
    if current.status == "approved" and c2.button("다시 초안으로", key=f"hist_reopen_{sid}"):
        reopen(current)
        st.session_state["schedule_id"] = sid
        st.session_state["history_note"] = "새 초안 버전을 만들었습니다. '결과·수정·승인' 탭에서 고칠 수 있습니다."
        st.rerun()
    with st.container(border=True):
        render_schedule(load(sid, ver), editable=False, prefix="history")


# ---------- 7) 후기 기록 (SERVICE.md 3.6) ----------
def review_tab() -> None:
    """확정된 스케줄의 활동별 별점·아이별 반응·메모. 저장하면 다음 생성의 추천에 반영됩니다."""
    approved = [r for r in list_schedules() if r["status"] == "approved"]
    if not approved:
        st.info("확정된 스케줄이 생기면 활동별 후기를 남길 수 있습니다.")
        return
    names = child_names()
    # 새로 확정된 스케줄이 생기면 맨 위(최근)로 다시 고르도록 key에 개수를 넣습니다
    sid = st.selectbox("확정된 스케줄", [r["id"] for r in approved], key=f"review_sid_{len(approved)}",
                       format_func=lambda i: next(f"{r['period_start']} ~ {r['period_end']} ({i})" for r in approved if r["id"] == i))
    sch = load(sid)
    done = {(r["slot_id"], r["child_id"]) for r in list_reviews(sid)}
    if not any(s.kind == "activity" for d in sch.days for s in d.slots):
        st.info("이 스케줄에는 후기를 남길 활동이 없습니다.")
    for day in sch.days:
        for s in (x for x in day.slots if x.kind == "activity"):
            kids = s.children or sch.children
            mark = " · ✅ 후기 있음" if any((s.slot_id, c) in done for c in kids) else ""
            with st.expander(f"{day.date} {s.start} {s.title}{mark}"):
                with st.form(f"review_{sid}_{s.slot_id}"):
                    answers = {}
                    for cid in kids:
                        c1, c2 = st.columns([1, 2])
                        stars = c1.slider(f"{names.get(cid, cid)} 별점", 1, 5, 4, key=f"st_{sid}_{s.slot_id}_{cid}")
                        reaction = c2.radio(f"{names.get(cid, cid)} 반응", REACTIONS, index=1, horizontal=True,
                                            key=f"re_{sid}_{s.slot_id}_{cid}")
                        answers[cid] = (stars, reaction)
                    memo = st.text_input("메모", max_chars=MAX_REVIEW_MEMO_CHARS, key=f"memo_{sid}_{s.slot_id}")
                    saved = st.form_submit_button("후기 저장")
                if saved:
                    errors = []
                    for cid, (stars, reaction) in answers.items():
                        errors += save_review(sid, s.slot_id, cid, stars, reaction, memo, activity_id=s.activity_id,
                                              title=s.title, domains=s.domains)
                    if errors:
                        for e in dict.fromkeys(errors):
                            st.error(e)
                    else:
                        # 형제가 같은 활동을 좋아하면 같은 문구가 아이마다 나와 한 번만 보여 줍니다
                        notes = list(dict.fromkeys(memory_notes(preferences(list(answers)))))
                        st.success("저장했습니다. 다음 생성에 반영됩니다."
                                   + ("\n\n" + "\n".join(f"- {n}" for n in notes) if notes else ""))


# ---------- 9) 화면 조립 ----------
def main() -> None:
    st.set_page_config(page_title="아이 주말·방학 스케줄", page_icon="🗓️", layout="wide")
    init_db()
    sidebar()
    st.title("아이 주말·방학 스케줄")
    tab_make, tab_result, tab_history, tab_review = st.tabs(["스케줄 만들기", "결과·수정·승인", "지난 스케줄", "후기 기록"])
    with tab_make:
        make_tab()
    with tab_result:
        result_tab()
    with tab_history:
        history_tab()
    with tab_review:
        review_tab()
    st.divider()
    st.caption(DISCLAIMER)


if __name__ == "__main__":
    main()
