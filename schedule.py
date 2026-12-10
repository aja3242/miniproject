# schedule.py - 스케줄 모델, 시간표 검증, 고정 일과 슬롯, 버전 저장, 슬롯 변경안 적용
import json
import uuid
from contextlib import closing
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from config import (APP_DB_PATH, SLOT_MINUTES, ACTIVITY_MIN_MINUTES, ACTIVITY_MAX_MINUTES,
                    DAY_START, DAY_END)
from db import connect, init_db, transaction


# ---------- 1) 모델 (SERVICE.md 3.10) ----------
class Role(BaseModel):
    child: str = Field(description="아이 id")
    role: str = Field(description="이 아이가 맡는 역할")
    difficulty: str = Field(default="보통", description="쉬움 / 보통 / 도전")


class Source(BaseModel):
    doc: str = Field(description="문서 이름. 예: 활동 카드")
    section: str = Field(description="섹션 이름. 예: act_012 겨울 공원 관찰 산책")

    def cite(self) -> str:
        return f"{self.doc} > {self.section}"


class ParentGuide(BaseModel):
    questions: list[str] = Field(default_factory=list, description="부모가 건넬 질문 2~3개")
    tip: str = Field(default="", description="상호작용 팁 1개")
    materials: list[str] = Field(default_factory=list, description="준비물")


class Event(BaseModel):
    url: str = Field(description="웹 검색으로 찾은 행사·장소 출처 링크")
    name: str = Field(default="", description="검색 결과에 적힌 행사·장소 이름 그대로 (근거 검증에 씀)")
    permanent: bool = Field(default=False, description="날짜와 상관없이 운영하는 상설 장소면 true (날짜 검증 생략)")
    notice: str = Field(default="", description="방문 전 확인 안내")


class Slot(BaseModel):
    slot_id: str
    start: str = Field(description="HH:MM, 30분 단위")
    end: str = Field(description="HH:MM, 30분 단위")
    kind: Literal["activity", "meal", "nap", "rest"] = "activity"
    fixed: bool = Field(default=False, description="고정 일과(식사·낮잠)면 true. 변경안 대상이 아님")
    children: list[str] = Field(default_factory=list, description="참여하는 아이 id. 비어 있으면 모두")
    title: str
    indoor: bool | None = None
    activity_id: str | None = None
    place: str = ""
    roles: list[Role] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    parent_guide: ParentGuide | None = None
    safety_note: str = ""
    event: Event | None = None


class Weather(BaseModel):
    available: bool = False
    tmax: float | None = None
    tmin: float | None = None
    precip_prob: int | None = None
    code: int | None = None
    summary: str = ""
    source: str = "open-meteo"
    # 미세먼지는 날씨와 예보 범위가 달라서 있음 여부를 따로 둡니다 (없으면 날씨 기준만 적용, SERVICE.md 3.2)
    air_available: bool = False
    pm10: float | None = None
    pm25: float | None = None
    indoor_reasons: list[str] = Field(default_factory=list)   # 야외 → 실내 전환 사유 (비, 폭염, 한파, 미세먼지)


class Day(BaseModel):
    date: str
    weather: Weather | None = None
    slots: list[Slot] = Field(default_factory=list)


class WeeklyTheme(BaseModel):
    week: int
    start: str
    end: str
    theme: str
    focus_domains: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list, description="대표 활동 2~3개")
    detailed: bool = False


class Schedule(BaseModel):
    schedule_id: str = ""
    version: int = 0
    status: Literal["draft", "approved", "rejected"] = "draft"
    period_start: str
    period_end: str
    children: list[str]
    weekly_plan: list[WeeklyTheme] = Field(default_factory=list)
    days: list[Day] = Field(default_factory=list)
    memory_used: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list, description="날씨·검색 실패 등 화면 안내")


class SlotPatch(BaseModel):
    """대화 수정의 변경안. 시간표 전체가 아니라 슬롯 하나만 바꿉니다 (SERVICE.md 3.4)."""
    slot_id: str
    before: dict = Field(default_factory=dict, description="제안을 만들 때의 슬롯 내용")
    after: Slot
    reason: str = ""


# ---------- 2) 시간 계산 ----------
def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def overlaps(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return to_min(a_start) < to_min(b_end) and to_min(b_start) < to_min(a_end)


def iter_dates(start: str, end: str) -> list[str]:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    return [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def find_slot(schedule: Schedule, slot_id: str) -> tuple[int, int] | None:
    """(날짜 인덱스, 슬롯 인덱스)를 돌려줍니다."""
    for di, day in enumerate(schedule.days):
        for si, slot in enumerate(day.slots):
            if slot.slot_id == slot_id:
                return di, si
    return None


# ---------- 3) 고정 일과 슬롯 ----------
def build_fixed_slots(day_index: int, children: list[dict]) -> list[Slot]:
    """아이별 일과(식사·낮잠)로 고정 슬롯을 만듭니다. 식사는 시간이 같으면 한 슬롯으로 합치고,
    낮잠은 아이마다 따로 만듭니다 (형제의 낮잠 시간이 다를 수 있음).
    children: profiles.child_context() 결과 목록"""
    meals: dict[tuple[str, str], list[str]] = {}
    naps: list[tuple[str, str, str]] = []
    for c in children:
        for start, end in c["routine"].get("meals", []):
            meals.setdefault((start, end), []).append(c["child_id"])
        for start, end in c["routine"].get("naps", []):
            naps.append((start, end, c["child_id"]))

    slots = []
    for (start, end), ids in sorted(meals.items()):
        slots.append(Slot(slot_id="", start=start, end=end, kind="meal", fixed=True,
                          children=ids, title="식사"))
    for start, end, cid in sorted(naps):
        slots.append(Slot(slot_id="", start=start, end=end, kind="nap", fixed=True,
                          children=[cid], title="낮잠"))
    slots.sort(key=lambda s: to_min(s.start))
    for i, s in enumerate(slots, start=1):
        s.slot_id = f"d{day_index}_f{i:02d}"
    return slots


# ---------- 4) 검증 ----------
def validate_schedule(schedule: Schedule, children: list[dict],
                      day_start: str = DAY_START, day_end: str = DAY_END) -> list[str]:
    """시간표 규칙 위반 사유(한글) 목록을 돌려줍니다. 비어 있으면 통과입니다.
    - 시각 형식과 30분 단위, 활동 길이(30~120분), 하루 시간 범위
    - 같은 아이가 참여하는 슬롯끼리 겹침
    - 활동이 아이의 식사·낮잠 시간을 침범"""
    errors = []
    all_ids = [c["child_id"] for c in children]
    routines = {c["child_id"]: c["routine"] for c in children}
    seen_ids = set()

    for day in schedule.days:
        for s in day.slots:
            label = f"{day.date} {s.start}~{s.end} '{s.title}'"
            if s.slot_id in seen_ids:
                errors.append(f"{label}: 슬롯 ID {s.slot_id}가 중복됩니다.")
            seen_ids.add(s.slot_id)
            try:
                start, end = to_min(s.start), to_min(s.end)
            except ValueError:
                errors.append(f"{label}: 시각 형식이 HH:MM이 아닙니다.")
                continue
            if start % SLOT_MINUTES or end % SLOT_MINUTES:
                errors.append(f"{label}: 시각이 {SLOT_MINUTES}분 단위가 아닙니다.")
            if end <= start:
                errors.append(f"{label}: 끝나는 시각이 시작 시각보다 빠르거나 같습니다.")
                continue
            if s.kind == "activity":
                if not ACTIVITY_MIN_MINUTES <= end - start <= ACTIVITY_MAX_MINUTES:
                    errors.append(f"{label}: 활동 길이는 {ACTIVITY_MIN_MINUTES}~{ACTIVITY_MAX_MINUTES}분이어야 합니다.")
                if start < to_min(day_start) or end > to_min(day_end):
                    errors.append(f"{label}: 하루 시간 범위({day_start}~{day_end})를 벗어났습니다.")
                for cid in (s.children or all_ids):
                    routine = routines.get(cid, {})
                    for ns, ne in routine.get("naps", []):
                        if overlaps(s.start, s.end, ns, ne):
                            errors.append(f"{label}: {cid}의 낮잠 시간({ns}~{ne})을 침범합니다.")
                    for ms, me in routine.get("meals", []):
                        if overlaps(s.start, s.end, ms, me):
                            errors.append(f"{label}: {cid}의 식사 시간({ms}~{me})을 침범합니다.")

        # 같은 아이가 참여하는 슬롯끼리만 겹침을 검사합니다 (형제가 다른 활동을 동시에 할 수 있음)
        slots = day.slots
        for i in range(len(slots)):
            for j in range(i + 1, len(slots)):
                a, b = slots[i], slots[j]
                # 활동과 고정 일과의 겹침은 위의 '침범' 사유로 이미 알렸으므로 같은 내용을 두 번 적지 않습니다
                if a.kind != b.kind and "activity" in (a.kind, b.kind) and (a.fixed or b.fixed):
                    continue
                shared = set(a.children or all_ids) & set(b.children or all_ids)
                if shared and overlaps(a.start, a.end, b.start, b.end):
                    errors.append(f"{day.date}: '{a.title}'({a.start}~{a.end})와 "
                                  f"'{b.title}'({b.start}~{b.end})가 겹칩니다 ({', '.join(sorted(shared))}).")
    return errors


# ---------- 5) 버전 저장 (SERVICE.md 3.5: 저장과 버전 기록은 한 트랜잭션) ----------
def _write_version(conn, schedule: Schedule, author: str, reason: str) -> None:
    conn.execute(
        "INSERT INTO schedule_versions (schedule_id, version, status, data, author, reason) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (schedule.schedule_id, schedule.version, schedule.status,
         schedule.model_dump_json(), author, reason),
    )


def save_new(schedule: Schedule, author: str = "agent", reason: str = "생성",
             path: str = APP_DB_PATH) -> Schedule:
    """새 스케줄을 버전 1로 저장합니다."""
    new = schedule.model_copy(deep=True)
    new.schedule_id = new.schedule_id or f"sch_{uuid.uuid4().hex[:8]}"
    new.version, new.status = 1, "draft"
    with transaction(path) as conn:
        conn.execute(
            "INSERT INTO schedules (id, status, current_version, period_start, period_end, children) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (new.schedule_id, new.status, new.version, new.period_start, new.period_end,
             json.dumps(new.children, ensure_ascii=False)),
        )
        _write_version(conn, new, author, reason)
    return new


def save_version(schedule: Schedule, author: str, reason: str,
                 status: str | None = None, path: str = APP_DB_PATH) -> Schedule:
    """현재 버전 다음 번호로 새 버전을 저장하고 스케줄 행을 갱신합니다."""
    new = schedule.model_copy(deep=True)
    if status:
        new.status = status
    with transaction(path) as conn:
        row = conn.execute("SELECT current_version FROM schedules WHERE id = ?",
                           (new.schedule_id,)).fetchone()
        if row is None:
            raise ValueError(f"저장된 스케줄이 없습니다: {new.schedule_id}")
        new.version = row["current_version"] + 1
        conn.execute(
            "UPDATE schedules SET status = ?, current_version = ?, "
            "updated_at = datetime('now', 'localtime') WHERE id = ?",
            (new.status, new.version, new.schedule_id),
        )
        _write_version(conn, new, author, reason)
    return new


def load(schedule_id: str, version: int | None = None, path: str = APP_DB_PATH) -> Schedule | None:
    """스케줄을 불러옵니다. version을 주지 않으면 현재 버전입니다."""
    with closing(connect(path)) as conn:
        if version is None:
            row = conn.execute("SELECT current_version FROM schedules WHERE id = ?",
                               (schedule_id,)).fetchone()
            if row is None:
                return None
            version = row["current_version"]
        row = conn.execute("SELECT data FROM schedule_versions WHERE schedule_id = ? AND version = ?",
                           (schedule_id, version)).fetchone()
    return Schedule.model_validate_json(row["data"]) if row else None


def list_versions(schedule_id: str, path: str = APP_DB_PATH) -> list[dict]:
    with closing(connect(path)) as conn:
        rows = conn.execute(
            "SELECT version, status, author, reason, created_at FROM schedule_versions "
            "WHERE schedule_id = ? ORDER BY version", (schedule_id,)).fetchall()
    return [dict(r) for r in rows]


def list_schedules(path: str = APP_DB_PATH) -> list[dict]:
    with closing(connect(path)) as conn:
        rows = conn.execute("SELECT * FROM schedules ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


# ---------- 6) 상태 전환 ----------
def approve(schedule: Schedule, path: str = APP_DB_PATH) -> Schedule:
    return save_version(schedule, "user", "승인", status="approved", path=path)


def reject(schedule: Schedule, reason: str = "", path: str = APP_DB_PATH) -> Schedule:
    return save_version(schedule, "user", f"거절: {reason}".strip(": "), status="rejected", path=path)


def reopen(schedule: Schedule, path: str = APP_DB_PATH) -> Schedule:
    """확정본을 '다시 초안으로' 돌려 새 초안 버전을 만듭니다."""
    return save_version(schedule, "user", "다시 초안으로", status="draft", path=path)


# ---------- 7) 슬롯 변경안 ----------
def make_patch(schedule: Schedule, slot_id: str, after: Slot, reason: str) -> SlotPatch:
    """변경안을 만들 때 현재 슬롯 내용을 함께 담아 둡니다 (수락 시점의 변경 여부 확인용)."""
    pos = find_slot(schedule, slot_id)
    before = schedule.days[pos[0]].slots[pos[1]].model_dump() if pos else {}
    return SlotPatch(slot_id=slot_id, before=before, after=after, reason=reason)


def check_patch(schedule: Schedule, patch: SlotPatch) -> str | None:
    """변경안을 적용할 수 없는 사유를 돌려줍니다. 적용 가능하면 None."""
    if schedule.status != "draft":
        return "승인 전 초안에서만 수정할 수 있습니다. '다시 초안으로'를 먼저 눌러 주세요."
    pos = find_slot(schedule, patch.slot_id)
    if pos is None:
        return f"없는 슬롯 ID입니다: {patch.slot_id}"
    current = schedule.days[pos[0]].slots[pos[1]]
    if current.fixed:
        return f"고정 일과(식사·낮잠) 슬롯은 바꿀 수 없습니다: {patch.slot_id}"
    if patch.after.fixed or patch.after.kind != "activity":
        return "변경안은 활동 슬롯이어야 합니다."
    if patch.after.slot_id != patch.slot_id:
        return f"변경안의 슬롯 ID({patch.after.slot_id})가 대상({patch.slot_id})과 다릅니다."
    if patch.before and current.model_dump() != patch.before:
        return "제안 이후 이 슬롯이 이미 바뀌어 변경안이 무효입니다."
    return None


def apply_patch(schedule: Schedule, patch: SlotPatch,
                children: list[dict]) -> tuple[Schedule | None, list[str]]:
    """변경안을 적용한 새 스케줄과 오류 목록을 돌려줍니다. 오류가 있으면 스케줄은 None입니다."""
    reason = check_patch(schedule, patch)
    if reason:
        return None, [reason]
    new = schedule.model_copy(deep=True)
    di, si = find_slot(new, patch.slot_id)
    new.days[di].slots[si] = patch.after.model_copy(deep=True)
    new.days[di].slots.sort(key=lambda s: to_min(s.start))
    errors = validate_schedule(new, children)
    return (None, errors) if errors else (new, [])


def accept_patch(schedule: Schedule, patch: SlotPatch, children: list[dict],
                 path: str = APP_DB_PATH) -> tuple[Schedule | None, list[str]]:
    """변경안을 검증해 적용하고, 수락 시 새 버전으로 저장합니다."""
    new, errors = apply_patch(schedule, patch, children)
    if errors:
        return None, errors
    return save_version(new, "agent", f"변경안 수락: {patch.reason}", path=path), []


if __name__ == "__main__":
    import os

    test_path = "schedule_selftest.sqlite"
    if os.path.exists(test_path):
        os.remove(test_path)
    init_db(test_path)

    # 3세(낮잠 13:00~15:00)와 8세(낮잠 없음) 형제
    kids = [
        {"child_id": "c3", "age": 3, "routine": {"meals": [["12:00", "12:30"]], "naps": [["13:00", "15:00"]]}},
        {"child_id": "c8", "age": 8, "routine": {"meals": [["12:00", "12:30"]], "naps": []}},
    ]
    fixed = build_fixed_slots(1, kids)
    print("고정 슬롯:", [(s.slot_id, s.title, s.start, s.end, s.children) for s in fixed])

    good = [
        Slot(slot_id="d1_s01", start="10:00", end="11:30", title="겨울 공원 관찰 산책", indoor=False),
        Slot(slot_id="d1_s02", start="13:00", end="14:00", title="조용한 그리기", children=["c8"]),
    ]
    sch = Schedule(period_start="2026-12-26", period_end="2026-12-26", children=["c3", "c8"],
                   days=[Day(date="2026-12-26", slots=sorted(fixed + good, key=lambda s: to_min(s.start)))])
    print("정상 스케줄 검증:", validate_schedule(sch, kids) or "통과")

    # 완료 확인 1: 겹침·낮잠 침범은 한글 사유가 나와야 합니다
    bad = sch.model_copy(deep=True)
    bad.days[0].slots.append(Slot(slot_id="d1_s03", start="11:00", end="12:00", title="블록 놀이"))
    bad.days[0].slots.append(Slot(slot_id="d1_s04", start="14:00", end="15:00", title="쿠키 굽기"))
    for e in validate_schedule(bad, kids):
        print("  위반:", e)

    # 완료 확인 2: 변경안 수락 후 버전 +1, 같은 슬롯의 오래된 변경안은 무효
    saved = save_new(sch, path=test_path)
    after1 = good[0].model_copy(update={"title": "실내 요가와 스트레칭 놀이", "indoor": True})
    after2 = good[0].model_copy(update={"title": "종이컵 탑 쌓기", "indoor": True})
    patch1 = make_patch(saved, "d1_s01", after1, "오전은 실내로")
    patch2 = make_patch(saved, "d1_s01", after2, "다른 실내 활동")   # 같은 시점에 만든 두 번째 제안
    v2, errs = accept_patch(saved, patch1, kids, path=test_path)
    print(f"변경안 1 수락: 버전 {saved.version} -> {v2.version}, 오류 {errs}")
    v3, errs = accept_patch(v2, patch2, kids, path=test_path)
    print(f"변경안 2 (오래된 제안): {errs}")
    fixed_patch = make_patch(v2, fixed[0].slot_id, after1.model_copy(update={"slot_id": fixed[0].slot_id}), "식사 바꾸기")
    print(f"고정 슬롯 변경안: {apply_patch(v2, fixed_patch, kids)[1]}")
    print(f"없는 슬롯 변경안: {check_patch(v2, SlotPatch(slot_id='d9_s99', after=after1))}")

    approved = approve(v2, path=test_path)
    print(f"승인 후 수정 시도: {check_patch(approved, make_patch(approved, 'd1_s01', after2, 'x'))}")
    draft = reopen(approved, path=test_path)
    print("버전 기록:", [(v["version"], v["status"], v["reason"]) for v in list_versions(draft.schedule_id, test_path)])
    os.remove(test_path)
