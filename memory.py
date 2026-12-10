# memory.py - 활동 후기 저장(app.sqlite 원본 + SqliteStore 장기 기억)과 다음 추천 반영 규칙
from contextlib import closing, contextmanager
from datetime import date, timedelta

from langgraph.store.sqlite import SqliteStore

from config import (APP_DB_PATH, STORE_DB_PATH, REACTIONS, REVIEW_LIKE_MIN_STARS,
                    REVIEW_DISLIKE_MAX_STARS, DISLIKE_EXCLUDE_DAYS, MAX_REVIEW_MEMO_CHARS)
from db import connect, transaction


# ---------- 1) Store 열기 (day7 long_term_memory.py의 store.put/get/search) ----------
@contextmanager
def open_store(path: str = STORE_DB_PATH):
    """앱을 껐다 켜도 남도록 SQLite 기반 Store를 엽니다. 처음 열 때 테이블을 만듭니다."""
    with SqliteStore.from_conn_string(path) as store:
        store.setup()
        yield store


def review_namespace(child_id: str) -> tuple[str, ...]:
    # Store 네임스페이스 라벨에는 점을 쓸 수 없습니다 (child_ 형식 id라 안전)
    return ("children", child_id, "reviews")


# ---------- 2) 후기 저장 ----------
def check_review(stars: int, reaction: str, memo: str) -> list[str]:
    errors = []
    if not 1 <= stars <= 5:
        errors.append("별점은 1~5점이어야 합니다.")
    if reaction not in REACTIONS:
        errors.append(f"반응은 {', '.join(REACTIONS)} 중 하나여야 합니다.")
    if len(memo) > MAX_REVIEW_MEMO_CHARS:
        errors.append(f"메모: {MAX_REVIEW_MEMO_CHARS}자 이내로 써 주세요 (지금 {len(memo)}자).")
    return errors


def save_review(schedule_id: str, slot_id: str, child_id: str, stars: int, reaction: str,
                memo: str = "", activity_id: str | None = None, title: str = "",
                domains: list[str] | None = None, reviewed_on: date | None = None,
                path: str = APP_DB_PATH, store_path: str = STORE_DB_PATH) -> list[str]:
    """후기를 저장하고 오류 목록을 돌려줍니다 (비어 있으면 성공).
    원본은 app.sqlite, 추천용 기억은 Store에 둡니다. 두 저장소는 한 트랜잭션으로 묶을 수 없으므로
    app.sqlite를 먼저 저장하고, Store 저장이 실패하면 기록만 남깁니다 (원본이 기준)."""
    errors = check_review(stars, reaction, memo)
    if errors:
        return errors
    reviewed_on = reviewed_on or date.today()
    with transaction(path) as conn:
        conn.execute(
            "INSERT INTO reviews (schedule_id, slot_id, activity_id, child_id, stars, reaction, memo) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (schedule_id, slot_id, activity_id, child_id, stars, reaction, memo),
        )
    try:
        with open_store(store_path) as store:
            store.put(review_namespace(child_id), f"{schedule_id}:{slot_id}", {
                "activity_id": activity_id or "",
                "title": title,
                "domains": domains or [],
                "stars": stars,
                "reaction": reaction,
                "memo": memo,
                "reviewed_on": reviewed_on.isoformat(),
            })
    except Exception as e:
        print(f"[memory] Store 저장 실패, app.sqlite 원본만 저장됨: {e}")
    return []


def list_reviews(schedule_id: str, path: str = APP_DB_PATH) -> list[dict]:
    """스케줄에 남긴 후기 원본 목록 (화면의 '후기 있음' 표시용)."""
    with closing(connect(path)) as conn:
        rows = conn.execute("SELECT slot_id, child_id, stars, reaction, memo, created_at FROM reviews "
                            "WHERE schedule_id = ? ORDER BY id", (schedule_id,)).fetchall()
    return [dict(r) for r in rows]


# ---------- 3) 추천 반영 규칙 (SERVICE.md 3.6) ----------
def is_liked(r: dict) -> bool:
    return r["reaction"] == "좋아함" or r["stars"] >= REVIEW_LIKE_MIN_STARS


def is_disliked(r: dict) -> bool:
    return r["reaction"] == "싫어함" or r["stars"] <= REVIEW_DISLIKE_MAX_STARS


def preferences(child_ids: list[str], today: date | None = None,
                store_path: str = STORE_DB_PATH, store=None) -> dict:
    """아이들의 후기로 추천 반영 정보를 만듭니다.
    store를 주면 그 Store를 쓰고(그래프 노드의 `*, store` 인자), 없으면 store_path를 엽니다.
    - liked: 좋아한 활동 (같은 유형·발달 영역을 우선 추천)
    - excluded_ids: 최근 14일 안에 싫어한 활동 id (추천하지 않음)
    - liked_domains: 좋아한 활동의 발달 영역"""
    if store is None:
        with open_store(store_path) as opened:
            return preferences(child_ids, today, store=opened)
    today = today or date.today()
    since = today - timedelta(days=DISLIKE_EXCLUDE_DAYS)
    liked, excluded, liked_domains = [], set(), []
    excluded_titles = {}
    for cid in child_ids:
        for item in store.search(review_namespace(cid), limit=200):
            r = {**item.value, "child_id": cid}
            if is_disliked(r):
                if r["activity_id"] and date.fromisoformat(r["reviewed_on"]) >= since:
                    excluded.add(r["activity_id"])
                    excluded_titles[r["activity_id"]] = r["title"] or r["activity_id"]
            elif is_liked(r):
                liked.append(r)
                liked_domains += r["domains"]
    # 형제 중 한 명이라도 싫어한 활동은 좋아한 목록에서도 뺍니다
    liked = [r for r in liked if r["activity_id"] not in excluded]
    return {
        "liked": liked,
        "excluded_ids": sorted(excluded),
        "excluded_titles": [excluded_titles[i] for i in sorted(excluded)],
        "liked_domains": list(dict.fromkeys(liked_domains)),
    }


def with_object_particle(word: str) -> str:
    """받침 유무로 목적격 조사 '을/를'을 붙입니다. 한글이 아닌 글자로 끝나면 '을(를)'."""
    last = word[-1] if word else ""
    if not "가" <= last <= "힣":
        return f"{word}을(를)"
    return f"{word}을" if (ord(last) - ord("가")) % 28 else f"{word}를"


def memory_prompt(prefs: dict) -> str:
    """에이전트 프롬프트에 넣을 기억 요약 (이름 없이 아이 id로만 적습니다)."""
    if not prefs["liked"] and not prefs["excluded_ids"]:
        return "저장된 후기 없음"
    lines = []
    for r in prefs["liked"][:10]:
        lines.append(f"- {r['child_id']}가 좋아함: {r['activity_id'] or '-'} {r['title']} (영역: {', '.join(r['domains'])})")
    if prefs["excluded_ids"]:
        lines.append(f"- 최근 {DISLIKE_EXCLUDE_DAYS}일 안에 싫어한 활동 (추천 금지): {', '.join(prefs['excluded_ids'])}")
    return "\n".join(lines)


def memory_notes(prefs: dict) -> list[str]:
    """결과 화면에 보여 줄 '지난 후기 반영' 문구."""
    # 같은 활동에 후기가 여러 번 있으면 한 번만 적습니다
    titles = list(dict.fromkeys(r["title"] for r in prefs["liked"]))[:3]
    notes = [f"지난 후기 반영: {with_object_particle(t)} 좋아해서 비슷한 활동을 넣었어요" for t in titles]
    if prefs["excluded_ids"]:
        notes.append(f"지난 후기 반영: 아이가 싫어한 활동({', '.join(prefs['excluded_titles'])})은 "
                     f"{DISLIKE_EXCLUDE_DAYS}일 동안 빼요")
    return notes


if __name__ == "__main__":
    import os
    from db import init_db
    from profiles import save_child
    from schedule import Schedule, save_new

    app_path, store_path = "memory_selftest.sqlite", "memory_store_selftest.sqlite"
    for p in [app_path, store_path]:
        if os.path.exists(p):
            os.remove(p)
    init_db(app_path)

    c3 = save_child("하늘", "2023-05", path=app_path)
    sch = save_new(Schedule(period_start="2026-12-19", period_end="2026-12-20", children=[c3]), path=app_path)

    print("잘못된 후기:", save_review(sch.schedule_id, "d1_s01", c3, 6, "최고", "가" * 201,
                                    path=app_path, store_path=store_path))
    save_review(sch.schedule_id, "d1_s01", c3, 5, "좋아함", "반죽을 계속 만졌어요", "act_015", "소금 반죽 놀이",
                ["예술경험", "신체운동·건강"], reviewed_on=date(2026, 12, 20), path=app_path, store_path=store_path)
    save_review(sch.schedule_id, "d1_s03", c3, 2, "싫어함", "무서워했어요", "act_021", "그림자 놀이와 손전등 이야기",
                ["예술경험"], reviewed_on=date(2026, 12, 20), path=app_path, store_path=store_path)

    # 완료 확인: Store를 새로 열어도(앱 재시작) 후기가 남고, 싫어한 활동이 제외 목록에 나옴
    prefs = preferences([c3], today=date(2026, 12, 26), store_path=store_path)
    print("제외 목록 (6일 뒤):", prefs["excluded_ids"])
    print("좋아한 영역:", prefs["liked_domains"])
    print("프롬프트용 기억:\n" + memory_prompt(prefs))
    print("화면 문구:", memory_notes(prefs))
    print("제외 목록 (20일 뒤):", preferences([c3], today=date(2027, 1, 9), store_path=store_path)["excluded_ids"])
    for p in [app_path, store_path]:
        os.remove(p)
