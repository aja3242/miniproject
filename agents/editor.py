# agents/editor.py - 대화 수정: 수정 모드 Supervisor로 슬롯 변경안(SlotPatch)을 만들고 규칙으로 검증
"""시간표 전체를 다시 쓰지 않고 바뀐 슬롯만 변경안으로 받습니다 (SERVICE.md 3.4).
변경안은 화면에서 수락할 때 schedule.accept_patch()로 새 버전이 저장됩니다."""
import json

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from agents.context import request_context
from agents.graph import extract_json, check_citations, _with_recorder
from agents.recorder import ToolRecorder
from agents.supervisor import make_supervisor, last_agent_text
from config import MAX_EDIT_CHARS
from safety import input_guard, refusal_message, check_text_limit, check_slot, weather_issue
from draft import expand_slot
from schedule import Schedule, Slot, SlotPatch, make_patch, apply_patch, find_slot

load_dotenv()

PATCH_FORMAT = (
    "[수정 모드 출력 형식]
"
    "- 바꿀 슬롯만 고른다. 고정 일과(fixed=true)는 바꾸지 않는다. slot_id와 시각 범위는 되도록 그대로 둔다.
"
    "- validate_timetable은 부르지 않는다 (변경안은 프로그램이 시간·안전·인용 규칙으로 검사한다).
"
    "- after는 짧은 형식으로 적는다: 활동 카드면 start·end·activity_id·children·roles(형제 공동일 때)·extra_question(선택), "
    "행사면 start·end·title·indoor·place·event. 제목·출처·부모 가이드는 프로그램이 활동 카드에서 채운다.
"
    "- 마지막 답에는 아래 모양의 JSON만 ```json 코드 블록 하나로 낸다.
"
    '{"patches": [{"slot_id": "d2_s03", "after": {"start": "15:00", "end": "16:00", "activity_id": "act_015"}, '
    '"reason": "바꾼 이유 한 문장"}]}'
)


# ---------- 1) 변경안 만들기 ----------
def propose_patches(schedule: Schedule, edit_request: str, config: RunnableConfig,
                    request: str = "") -> tuple[list[SlotPatch], list[str]]:
    """(검증을 통과한 변경안 목록, 안내·거부 사유 목록)을 돌려줍니다."""
    errors = check_text_limit(edit_request, MAX_EDIT_CHARS, "수정 요청")
    if errors:
        return [], errors
    if schedule.status != "draft":
        return [], ["승인 전 초안에서만 수정할 수 있습니다. '다시 초안으로'를 먼저 눌러 주세요."]
    blocked, reason = input_guard(edit_request)
    if blocked:
        return [], [refusal_message(reason).content]

    cfg = config.get("configurable", {})
    children = cfg.get("children", [])
    ctx = request_context(request, schedule.period_start, schedule.period_end, children, cfg.get("family"))
    current = json.dumps(schedule.model_dump(include={"period_start", "period_end", "children", "days"}),
                         ensure_ascii=False)
    message = f"{ctx}\n\n[현재 시간표]\n{current}\n\n[부모 수정 요청] {edit_request}\n\n{PATCH_FORMAT}"
    rec = ToolRecorder()
    result = make_supervisor("edit").invoke({"messages": [HumanMessage(message)]},
                                            _with_recorder(config, rec, cfg.get("excluded_ids", [])))
    composer_text = last_agent_text(result["messages"], "composer")
    coach_text = last_agent_text(result["messages"], "coach")
    # Supervisor가 간혹 변경안 JSON을 코치에게 쓰게 하므로 코치 답에서도 찾습니다 (같은 규칙 검사를 거침)
    data = extract_json(composer_text) or extract_json(coach_text) or {}

    # 인용 허용 범위: 이번 수정에서 검색된 섹션 + 기존 시간표에 이미 있던 출처(검증을 통과한 것)
    allowed = set(rec.cites) | {src.cite() for d in schedule.days for s in d.slots for src in s.sources}
    urls = set(rec.event_urls) | {s.event.url for d in schedule.days for s in d.slots if s.event}
    ages = {c["child_id"]: c["age"] for c in children}
    patches, notes = [], []
    for item in data.get("patches", []):
        try:
            # 짧은 형식의 변경 후 슬롯을 활동 카드 정보로 채웁니다 (SERVICE.md 3.9)
            after = Slot.model_validate({**expand_slot(item["after"], ages), "slot_id": item["slot_id"]})
        except Exception as e:
            notes.append(f"{item.get('slot_id', '?')}: 변경안 형식 오류 ({str(e)[:80]})")
            continue
        patch = make_patch(schedule, item["slot_id"], after, item.get("reason", ""))
        problems = check_patch_rules(schedule, patch, children, ages, allowed, urls, rec.event_texts)
        if problems:
            notes.append(f"{item['slot_id']} 변경안 제외: {problems[0]}")
            continue
        patches.append(patch)
    if not patches and not notes:
        # 맞는 활동 카드가 없으면 코치가 이유·대안만 답하고 일정 편성 담당까지 가지 않습니다.
        # 그 설명을 그대로 보여 줘야 요청이 무시된 것처럼 보이지 않습니다 (SERVICE.md 3.4)
        explain = "" if data else (composer_text or coach_text)
        notes.append(explain.strip()[:1500] if explain.strip()
                     else "바꿀 슬롯을 찾지 못했습니다. 요청을 조금 더 구체적으로 적어 주세요.")
    return patches, notes


def check_patch_rules(schedule: Schedule, patch: SlotPatch, children: list[dict], ages: dict[str, int],
                      allowed: set[str], urls: set[str], event_texts: dict[str, str] | None = None) -> list[str]:
    """변경안 하나를 적용해 보고 시간·안전·인용 규칙을 모두 검사합니다. 감독 문구는 이때 붙입니다."""
    new, errors = apply_patch(schedule, patch, children)
    if errors:
        return errors
    day = new.days[find_slot(new, patch.slot_id)[0]]
    slot = day.slots[find_slot(new, patch.slot_id)[1]]
    violations, notices = check_slot(slot, ages, day.date)
    if violations:
        return [v.reason for v in violations]
    one_day = Schedule(period_start=day.date, period_end=day.date, children=schedule.children,
                       days=[day.model_copy(update={"slots": [slot]})])
    # 이번 수정에서 새로 검색된 행사는 이름·날짜까지, 기존 시간표에 있던 행사는 링크만 확인합니다
    cite_errors = check_citations(one_day, allowed, urls, event_texts)
    if cite_errors:
        return cite_errors
    if notices:
        existing = [n for n in patch.after.safety_note.split(" / ") if n]
        patch.after.safety_note = " / ".join(dict.fromkeys(existing + notices))
    issue = weather_issue(slot, day.weather)
    if issue:
        return [issue]
    return []


if __name__ == "__main__":
    from datetime import date, timedelta
    from agents.context import make_run_config
    from db import init_db
    from schedule import Day, Source, ParentGuide, build_fixed_slots, save_new, accept_patch, list_versions

    # 교육용 더미 데이터: 4세 아이 주말, 일요일 오전·오후 모두 야외 활동인 초안
    init_db()
    kids = [{"id": "child_demo4", "name": "김하늘", "birth_ym": "2022-05", "interests": ["공룡"],
             "goal_domains": ["의사소통"], "routine": None}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 40, "preference": "상관없음"}
    cfg = make_run_config(kids, family, "editor-demo")
    ctx = cfg["configurable"]["children"]
    sun = date.today() + timedelta(days=(6 - date.today().weekday()) % 7)
    guide = ParentGuide(questions=["무엇이 보여?", "어떤 소리가 나?"], tip="아이 속도에 맞춰 천천히", materials=[])

    def outdoor(slot_id: str, start: str, end: str, act: str, title: str, domains: list[str]) -> Slot:
        return Slot(slot_id=slot_id, start=start, end=end, title=title, activity_id=act, indoor=False, place="공원",
                    domains=domains, sources=[Source(doc="활동 카드", section=f"{act} {title}")], parent_guide=guide)

    day = Day(date=sun.isoformat(), slots=build_fixed_slots(1, ctx) + [
        outdoor("d1_s01", "09:30", "11:00", "act_012", "겨울 공원 관찰 산책", ["자연탐구", "신체운동·건강"]),
        outdoor("d1_s02", "15:00", "16:00", "act_011", "놀이터 미끄럼틀과 그네", ["신체운동·건강", "사회관계"]),
    ])
    draft = save_new(Schedule(period_start=day.date, period_end=day.date, children=["child_demo4"], days=[day]))
    patches, notes = propose_patches(draft, "일요일 오후는 실내로 바꿔줘", cfg)
    for p in patches:
        print(f"[변경안] {p.slot_id}: {p.before.get('title')}({p.before.get('start')}~{p.before.get('end')}, "
              f"실내={p.before.get('indoor')}) → {p.after.title}({p.after.start}~{p.after.end}, 실내={p.after.indoor}) "
              f"| 인용 {[s.cite() for s in p.after.sources]} | 사유: {p.reason}")
    print("안내:", notes)
    print("오전 슬롯을 건드렸는가:", any(p.slot_id == "d1_s01" for p in patches))
    if patches:
        saved, errors = accept_patch(draft, patches[0], ctx)
        print("수락 결과:", errors or f"v{saved.version}", [(v["version"], v["reason"]) for v in list_versions(draft.schedule_id)])
