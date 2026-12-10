# profiles.py - 아이 프로필·가족 설정 저장과 조회, 나이 계산, 연령대별 기본 일과
import copy
import json
import uuid
from contextlib import closing
from datetime import date

from config import APP_DB_PATH, DEFAULT_ROUTINES, age_band
from db import connect, init_db, transaction


# ---------- 1) 나이 계산 ----------
def age_at(birth_ym: str, on: date) -> tuple[int, int]:
    """생년월('YYYY-MM')과 기준 날짜로 (만 나이, 남은 개월 수)를 돌려줍니다.
    일(日)은 모르므로 태어난 달의 1일생으로 봅니다."""
    year, month = (int(x) for x in birth_ym.split("-"))
    total_months = (on.year - year) * 12 + (on.month - month)
    if total_months < 0:
        raise ValueError(f"생년월({birth_ym})이 기준 날짜({on})보다 늦습니다.")
    return total_months // 12, total_months % 12


def age_label(birth_ym: str, on: date) -> str:
    """'3세 7개월' 형식 문자열 (화면과 프롬프트용)."""
    years, months = age_at(birth_ym, on)
    return f"{years}세 {months}개월"


def default_routine(age: int) -> dict:
    """연령대별 기본 일과를 복사해 돌려줍니다. 프로필에서 고쳐도 원본 상수는 그대로 둡니다."""
    return copy.deepcopy(DEFAULT_ROUTINES[age_band(age)])


# ---------- 2) 아이 프로필 ----------
def save_child(name: str, birth_ym: str, interests: list[str] | None = None,
               goal_domains: list[str] | None = None, routine: dict | None = None,
               child_id: str | None = None, path: str = APP_DB_PATH) -> str:
    """아이 프로필을 저장하고 id를 돌려줍니다. child_id를 주면 덮어씁니다.
    일과를 주지 않으면 오늘 나이 기준 기본 일과를 넣습니다."""
    if routine is None:
        routine = default_routine(age_at(birth_ym, date.today())[0])
    child_id = child_id or f"child_{uuid.uuid4().hex[:8]}"
    with transaction(path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO children (id, name, birth_ym, interests, goal_domains, routine) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (child_id, name, birth_ym,
             json.dumps(interests or [], ensure_ascii=False),
             json.dumps(goal_domains or [], ensure_ascii=False),
             json.dumps(routine, ensure_ascii=False)),
        )
    return child_id


def _child_row(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "birth_ym": row["birth_ym"],
        "interests": json.loads(row["interests"]),
        "goal_domains": json.loads(row["goal_domains"]),
        "routine": json.loads(row["routine"]),
    }


def list_children(path: str = APP_DB_PATH) -> list[dict]:
    with closing(connect(path)) as conn:
        rows = conn.execute("SELECT * FROM children ORDER BY birth_ym").fetchall()
    return [_child_row(r) for r in rows]


def get_child(child_id: str, path: str = APP_DB_PATH) -> dict | None:
    with closing(connect(path)) as conn:
        row = conn.execute("SELECT * FROM children WHERE id = ?", (child_id,)).fetchone()
    return _child_row(row) if row else None


def delete_child(child_id: str, path: str = APP_DB_PATH) -> None:
    """프로필을 지웁니다. 후기가 남아 있으면 외래 키 때문에 실패하므로 후기를 먼저 지웁니다."""
    with transaction(path) as conn:
        conn.execute("DELETE FROM reviews WHERE child_id = ?", (child_id,))
        conn.execute("DELETE FROM children WHERE id = ?", (child_id,))


def child_context(child: dict, on: date) -> dict:
    """에이전트에 넘길 아이 정보. 이름과 생년월은 빼고 id·나이·관심사·발달 목표·일과만 담습니다
    (외부로 나가는 요청에 개인정보가 섞이지 않게 처음부터 덜어 냅니다, SERVICE.md 3.1)."""
    years, months = age_at(child["birth_ym"], on)
    return {
        "child_id": child["id"],
        "age": years,
        "age_label": f"{years}세 {months}개월",
        "interests": child["interests"],
        "goal_domains": child["goal_domains"],
        "routine": child.get("routine") or default_routine(years),   # 일과가 비어 있으면 연령대 기본값
    }


# ---------- 3) 가족 설정 ----------
def save_family(region: str, transport: str, max_travel_min: int, preference: str,
                lat: float | None = None, lon: float | None = None,
                path: str = APP_DB_PATH) -> None:
    """우리 가족 설정(한 행)을 저장합니다."""
    with transaction(path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO family (id, region, lat, lon, transport, max_travel_min, preference) "
            "VALUES (1, ?, ?, ?, ?, ?, ?)",
            (region, lat, lon, transport, max_travel_min, preference),
        )


def get_family(path: str = APP_DB_PATH) -> dict | None:
    with closing(connect(path)) as conn:
        row = conn.execute("SELECT * FROM family WHERE id = 1").fetchone()
    return dict(row) if row else None


if __name__ == "__main__":
    import os

    test_path = "profiles_selftest.sqlite"
    if os.path.exists(test_path):
        os.remove(test_path)
    init_db(test_path)

    # 완료 확인: 2023-05생 아이가 2026-12-26 기준 3세 7개월, 2~3세 기본 일과
    on = date(2026, 12, 26)
    print(f"2023-05생 @ {on}: {age_label('2023-05', on)}")

    cid = save_child("하늘", "2023-05", ["공룡", "그림"], ["의사소통"],
                     routine=default_routine(age_at("2023-05", on)[0]), path=test_path)
    sid = save_child("바다", "2018-03", ["과학"], ["자연탐구"], path=test_path)
    save_family("성남시 분당구", "자가용", 40, "상관없음", path=test_path)

    child = get_child(cid, test_path)
    print(f"저장된 일과(낮잠): {child['routine']['naps']}  (2~3세 기본값: [('13:00', '15:00')])")
    print(f"아이 목록: {[(c['name'], c['birth_ym']) for c in list_children(test_path)]}")
    print(f"에이전트용 정보(이름 없음): {child_context(child, on)}")
    print(f"가족 설정: {get_family(test_path)}")
    os.remove(test_path)
