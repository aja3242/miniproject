# draft.py - 일정 편성 담당의 짧은 배치 JSON을 활동 카드 정보·고정 일과로 채워 전체 스케줄로 바꿈
"""일정 편성 담당(LLM)은 시각·활동 카드 id·참여 아이·형제 역할·관심사 맞춤 질문 1개만 냅니다.
제목·장소·발달 영역·교과·출처·부모 질문·팁·준비물, 식사·낮잠 고정 슬롯, 슬롯 id는 여기서 채웁니다.
생성 시간의 대부분이 LLM이 긴 시간표 JSON을 쓰는 데 들었기 때문입니다 (SERVICE.md 3.9, 2026-12-10 속도 개선).
실습 코드에 대응 함수가 없어 새로 만들었고, 카드 파싱은 build_chroma.py의 load_chunks·parse_fields를 그대로 씁니다."""
import re
from functools import lru_cache

from dotenv import load_dotenv

from config import DOMAINS, SUBJECTS
from schedule import build_fixed_slots, to_min

load_dotenv()

SCHOOL_AGE = 7          # 교과 연계 태그는 초등(만 7세 이상) 아이가 참여할 때만 붙입니다
MAX_QUESTIONS = 3       # 부모 질문은 2~3개 (SERVICE.md 3.3)


# ---------- 1) 활동 카드 원문 ----------
@lru_cache(maxsize=1)
def card_details() -> dict[str, dict]:
    """활동 카드 id -> 화면에 그대로 옮길 정보 (카드 원문에서 읽음, 임베딩 없음)."""
    from build_chroma import load_chunks, parse_fields   # 무거운 import라 필요할 때만 불러옵니다
    cards = {}
    for c in load_chunks():
        meta = c.metadata
        if meta["doc_type"] != "activity":
            continue
        fields = parse_fields(c.page_content)
        cards[meta["activity_id"]] = {
            "title": meta["activity_name"],
            "indoor": meta["indoor"],
            "place": "집" if meta["indoor"] and not meta["outing"] else meta["place"],
            "domains": [d for d in re.split(r"[,，]\s*", meta["domains"]) if d in DOMAINS][:3],
            "subjects": [s for s in re.split(r"[,，]\s*", meta["subjects"]) if s in SUBJECTS],
            "source": {"doc": meta["doc"], "section": meta["section"]},
            "questions": re.findall(r'"([^"]+)"', fields.get("부모 질문", "")),
            "tip": fields.get("부모 팁", ""),
            "materials": [m for m in re.split(r",\s*", fields.get("준비물", "")) if m and m != "없음"],
        }
    return cards


# ---------- 2) 슬롯 하나 채우기 ----------
def expand_slot(raw: dict, ages: dict[str, int]) -> dict:
    """짧은 슬롯을 Slot 구조로 채웁니다. 이미 적힌 값은 그대로 두고 빈 칸만 카드에서 채웁니다
    (예전처럼 전체를 적은 슬롯이 와도 그대로 통과)."""
    slot = dict(raw)
    slot.setdefault("kind", "activity")
    slot.setdefault("children", [])
    slot.setdefault("slot_id", "")
    card = card_details().get(slot.get("activity_id") or "")
    extra = (slot.pop("extra_question", "") or "").strip()
    # 행사 슬롯은 카드가 없어 일정 편성 담당이 질문·팁을 위로 적습니다 → 부모 가이드로 옮김
    questions, tip = slot.pop("questions", None), slot.pop("tip", None)
    if (questions or tip) and not slot.get("parent_guide"):
        slot["parent_guide"] = {"questions": list(questions or []), "tip": tip or "", "materials": []}
    if slot["kind"] == "rest":
        slot.setdefault("title", "쉬기")
    if slot["kind"] != "activity" or card is None:
        slot.setdefault("title", slot.get("event", {}).get("name", "") if slot.get("event") else "")
        return slot
    who = slot["children"] or list(ages)
    slot.setdefault("title", card["title"])
    slot.setdefault("indoor", card["indoor"])
    if not slot.get("place"):
        slot["place"] = card["place"]
    if not slot.get("domains"):
        slot["domains"] = card["domains"]
    if not slot.get("subjects"):
        slot["subjects"] = card["subjects"] if any(ages.get(c, 0) >= SCHOOL_AGE for c in who) else []
    if not slot.get("sources"):
        slot["sources"] = [card["source"]]
    if not slot.get("parent_guide"):
        questions = card["questions"][:MAX_QUESTIONS - 1] if extra else card["questions"][:MAX_QUESTIONS]
        if extra and extra not in questions:
            questions.append(extra)
        slot["parent_guide"] = {"questions": questions, "tip": card["tip"], "materials": card["materials"]}
    if len(who) < 2:
        slot["roles"] = []           # 아이가 한 명이면 형제 역할을 적지 않습니다
    return slot


# ---------- 3) 시간표 전체 채우기 ----------
def expand_draft(data: dict, children_ctx: list[dict]) -> dict:
    """짧은 배치 JSON → Schedule 구조 dict. 고정 일과는 코드가 넣고(LLM이 적은 식사·낮잠은 버림),
    활동 슬롯 id는 날짜순번·시각순으로 'd{n}_s{nn}'을 붙입니다."""
    ages = {c["child_id"]: c["age"] for c in children_ctx}
    days = sorted(data.get("days", []), key=lambda d: d.get("date", ""))
    out_days = []
    for i, day in enumerate(days, start=1):
        fixed = [s.model_dump() for s in build_fixed_slots(i, children_ctx)]
        free = [expand_slot(s, ages) for s in day.get("slots", [])
                if s.get("kind", "activity") not in ("meal", "nap") and not s.get("fixed")]
        free.sort(key=lambda s: to_min(s.get("start", "00:00")))
        for n, s in enumerate(free, start=1):
            s["slot_id"] = f"d{i}_s{n:02d}"
        slots = sorted(fixed + free, key=lambda s: to_min(s.get("start", "00:00")))
        out_days.append({"date": day.get("date", ""), "slots": slots})
    dates = [d["date"] for d in out_days if d["date"]]
    return {"period_start": data.get("period_start") or (min(dates) if dates else ""),
            "period_end": data.get("period_end") or (max(dates) if dates else ""),
            "children": data.get("children") or list(ages),
            "days": out_days, "notices": data.get("notices", [])}


def compact_schedule(schedule: dict) -> dict:
    """전체 스케줄 → 짧은 배치 JSON (재생성 때 일정 편성 담당에게 직전 시간표를 짧게 보여 주기 위해)."""
    days = []
    for d in schedule.get("days", []):
        slots = []
        for s in d.get("slots", []):
            if s.get("fixed"):
                continue
            item = {"start": s["start"], "end": s["end"]}
            if s.get("kind", "activity") != "activity":
                item.update(kind=s["kind"], title=s.get("title", ""))
            elif s.get("activity_id"):
                item["activity_id"] = s["activity_id"]
            else:
                item.update(title=s.get("title", ""), indoor=s.get("indoor"), place=s.get("place", ""),
                            event=s.get("event"))
            if s.get("children"):
                item["children"] = s["children"]
            if s.get("roles"):
                item["roles"] = s["roles"]
            slots.append(item)
        days.append({"date": d["date"], "slots": slots})
    return {"days": days, "notices": schedule.get("notices", [])}


if __name__ == "__main__":
    import json
    from profiles import default_routine
    from safety import check_schedule
    from schedule import Schedule, validate_schedule

    # 교육용 더미 데이터: 8세·3세 형제의 하루 (짧은 배치 JSON)
    kids = [{"child_id": "c8", "age": 8, "age_label": "8세", "routine": default_routine(8)},
            {"child_id": "c3", "age": 3, "age_label": "3세 7개월", "routine": default_routine(3)}]
    compact = {"days": [{"date": "2026-12-12", "slots": [
        {"start": "09:00", "end": "10:30", "activity_id": "act_019",
         "roles": [{"child": "c8", "role": "계량하고 레시피 읽기", "difficulty": "보통"},
                   {"child": "c3", "role": "반죽 섞고 모양 찍기", "difficulty": "쉬움"}],
         "extra_question": "공룡 모양 쿠키를 만들어 볼까?"},
        {"start": "13:30", "end": "14:30", "activity_id": "act_033", "children": ["c8"]},
        {"start": "15:30", "end": "16:00", "kind": "rest"},
        {"start": "08:00", "end": "08:30", "kind": "meal", "title": "LLM이 적은 식사 (버려짐)"}]}],
        "notices": ["교육용 더미 확인"]}
    full = Schedule.model_validate(expand_draft(compact, kids))
    for s in full.days[0].slots:
        print(f"{s.slot_id} {s.start}-{s.end} {s.kind:8} {s.title} | 출처 {[x.cite() for x in s.sources]} "
              f"| 교과 {s.subjects} | 역할 {len(s.roles)}")
    cookie = next(s for s in full.days[0].slots if s.activity_id == "act_019")
    print("쿠키 질문:", cookie.parent_guide.questions, "/ 준비물:", cookie.parent_guide.materials)
    print("시간 규칙:", validate_schedule(full, kids) or "통과", "/ 안전 규칙:",
          [v.reason for v in check_schedule(full, {"c8": 8, "c3": 3})] or "통과")
    print("짧은 형식 크기:", len(json.dumps(compact, ensure_ascii=False)), "자 → 전체:",
          len(json.dumps(full.model_dump(), ensure_ascii=False)), "자")
    print("다시 짧게:", json.dumps(compact_schedule(full.model_dump()), ensure_ascii=False)[:200])
