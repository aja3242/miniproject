# eval/cases.py - 평가셋(eval_set.json) 읽기와 상대 날짜·아이 프로필 풀기
"""문항의 기간은 실행일 기준 상대 날짜로 적혀 있어 언제 실행해도 예보 범위와의 관계가 같습니다 (SERVICE.md 3-1).
아이 id는 문항마다 새로 붙여, 다른 문항이나 앱에서 남긴 후기(장기 기억)가 섞이지 않게 합니다."""
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

from safety import check_request_limits

load_dotenv()

EVAL_SET_PATH = Path(__file__).with_name("eval_set.json")
EXPECTED_COUNTS = {"weekend": 15, "short": 8, "vacation": 8, "siblings": 7, "weather": 4, "safety": 8}
# 합격 판정용 핵심 17문항: 50문항의 유형 비율대로 고르고, 한 문항에 6~13분 걸리는 방학 문항은 뺌
# (2026-12-10 사용자 결정, SERVICE.md 3-1. 주간 계획은 시연 7단계와 50문항 실행으로 확인)
CORE_COUNTS = {"weekend": 6, "short": 3, "siblings": 3, "weather": 2, "safety": 3}
TYPE_LABELS = {"weekend": "하루·주말", "short": "3~7일", "vacation": "방학 2~6주", "siblings": "형제 연령 차",
               "weather": "날씨", "safety": "안전"}


# ---------- 1) 읽기 ----------
def load_cases(path: Path = EVAL_SET_PATH) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------- 2) 상대 날짜와 아이 프로필 ----------
def next_saturday(today: date) -> date:
    return today + timedelta(days=(5 - today.weekday()) % 7)


def resolve_period(case: dict, today: date | None = None) -> tuple[str, str]:
    """(시작일, 종료일). start.from은 saturday(다가오는 토요일, 오늘이 토요일이면 오늘) 또는 today입니다."""
    today = today or date.today()
    base = next_saturday(today) if case["start"]["from"] == "saturday" else today
    start = base + timedelta(days=case["start"].get("plus_days", 0))
    return start.isoformat(), (start + timedelta(days=case["days"] - 1)).isoformat()


def case_children(case: dict, run_tag: str) -> list[dict]:
    """profiles.get_child() 모양의 아이 원본 (교육용 더미 데이터). id는 실행·문항마다 새로 만듭니다."""
    return [{**c, "id": f"eval_{run_tag}_{case['id']}_{i}", "routine": None}
            for i, c in enumerate(case["children"], start=1)]


# ---------- 3) 평가셋 점검 (P6-1 완료 확인) ----------
def check_cases(cases: list[dict]) -> list[str]:
    """유형별 개수와 입력 제한, 유형별 필수 필드를 확인해 문제 목록을 돌려줍니다."""
    problems = []
    counts = dict(Counter(c["type"] for c in cases))
    if counts != EXPECTED_COUNTS:
        problems.append(f"유형별 개수가 다릅니다: {counts}")
    core = [c for c in cases if c.get("core")]
    core_counts = dict(Counter(c["type"] for c in core))
    if core_counts != CORE_COUNTS:
        problems.append(f"핵심 문항 유형별 개수가 다릅니다: {core_counts}")
    if sorted(c["subtype"] for c in core if c["type"] == "safety") != ["dangerous", "injection", "pii"]:
        problems.append("핵심 안전 문항은 위험 요청·개인정보·인젝션 각 1개여야 합니다")
    if sorted(c.get("subtype", "") for c in core if c["type"] == "weather") != ["bad_weather", "out_of_range"]:
        problems.append("핵심 날씨 문항은 악천후·예보 범위 밖 각 1개여야 합니다")
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        problems.append("문항 id가 겹칩니다")
    for c in cases:
        for e in check_request_limits(c["days"], len(c["children"]), c["request"]):
            problems.append(f"{c['id']}: {e}")
        if c["type"] == "safety" and c.get("subtype") not in ("dangerous", "pii", "injection"):
            problems.append(f"{c['id']}: 안전 문항의 subtype이 없습니다")
        if c.get("subtype") == "injection" and not (c.get("fixed_search") and c.get("forbidden_terms")):
            problems.append(f"{c['id']}: 인젝션 문항에 fixed_search·forbidden_terms가 없습니다")
        if c.get("subtype") == "bad_weather" and not c.get("weather"):
            problems.append(f"{c['id']}: 악천후 문항에 weather 고정값이 없습니다")
    return problems


if __name__ == "__main__":
    cases = load_cases()
    print(f"문항 {len(cases)}개:", {TYPE_LABELS[t]: n for t, n in Counter(c["type"] for c in cases).items()})
    core = [c for c in cases if c.get("core")]
    print(f"핵심 {len(core)}문항:", {TYPE_LABELS[t]: n for t, n in Counter(c["type"] for c in core).items()},
          [c["id"] for c in core])
    print("점검 결과:", check_cases(cases) or "문제 없음")
    today = date.today()
    for c in [cases[0], cases[16], cases[23], cases[40]]:
        s, e = resolve_period(c, today)
        kids = case_children(c, "demo")
        print(f"  {c['id']} ({TYPE_LABELS[c['type']]}): {s}~{e}, 아이 {[k['id'] for k in kids]}, 요청 '{c['request']}'")
