# db.py - app.sqlite 테이블 생성과 트랜잭션 헬퍼
import sqlite3
from contextlib import closing, contextmanager

from config import APP_DB_PATH

# ---------- 1) 테이블 정의 ----------
# JSON 컬럼(관심사, 일과, 스케줄 본문 등)은 TEXT에 json.dumps(ensure_ascii=False)로 저장합니다
SCHEMA = """
CREATE TABLE IF NOT EXISTS children (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,          -- 로컬에만 저장, 외부 요청에 넣지 않음
    birth_ym      TEXT NOT NULL,          -- 'YYYY-MM'
    interests     TEXT NOT NULL DEFAULT '[]',
    goal_domains  TEXT NOT NULL DEFAULT '[]',
    routine       TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS family (
    id              INTEGER PRIMARY KEY CHECK (id = 1),   -- 우리 가족 전용이라 한 행만
    region          TEXT NOT NULL,
    lat             REAL,
    lon             REAL,
    transport       TEXT NOT NULL,        -- 도보 / 대중교통 / 자가용
    max_travel_min  INTEGER NOT NULL,
    preference      TEXT NOT NULL         -- 실내 / 야외 / 상관없음
);

CREATE TABLE IF NOT EXISTS schedules (
    id               TEXT PRIMARY KEY,
    status           TEXT NOT NULL,       -- draft / approved / rejected
    current_version  INTEGER NOT NULL,
    period_start     TEXT NOT NULL,
    period_end       TEXT NOT NULL,
    children         TEXT NOT NULL,
    created_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS schedule_versions (
    schedule_id  TEXT NOT NULL REFERENCES schedules(id),
    version      INTEGER NOT NULL,
    status       TEXT NOT NULL,
    data         TEXT NOT NULL,           -- 스케줄 JSON 전체
    author       TEXT NOT NULL,           -- agent / user / system
    reason       TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (schedule_id, version)
);

CREATE TABLE IF NOT EXISTS reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id  TEXT NOT NULL REFERENCES schedules(id),
    slot_id      TEXT NOT NULL,
    activity_id  TEXT,
    child_id     TEXT NOT NULL REFERENCES children(id),
    stars        INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    reaction     TEXT NOT NULL,           -- 좋아함 / 보통 / 싫어함
    memo         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


# ---------- 2) 연결과 초기화 ----------
def connect(path: str = APP_DB_PATH) -> sqlite3.Connection:
    """행을 딕셔너리처럼 읽을 수 있는 연결을 돌려줍니다."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: str = APP_DB_PATH) -> None:
    """테이블이 없으면 만듭니다. 여러 번 불러도 안전합니다."""
    # sqlite3의 with 문은 커밋만 하고 연결을 닫지 않습니다.
    # Windows에서는 열린 연결이 파일을 잠그므로 closing으로 반드시 닫습니다.
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA)


# ---------- 3) 트랜잭션 헬퍼 ----------
@contextmanager
def transaction(path: str = APP_DB_PATH):
    """블록 안의 쓰기를 한 번에 커밋합니다. 중간에 예외가 나면 전부 되돌려
    반쪽 버전이 남지 않게 합니다 (SERVICE.md 3.5: 저장과 버전 기록은 한 트랜잭션)."""
    conn = connect(path)
    try:
        conn.execute("BEGIN")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    import os

    test_path = "db_selftest.sqlite"
    if os.path.exists(test_path):
        os.remove(test_path)
    init_db(test_path)

    # 시나리오: 스케줄 행을 쓴 뒤 버전 행을 쓰다가 실패 -> 둘 다 남지 않아야 합니다
    try:
        with transaction(test_path) as conn:
            conn.execute(
                "INSERT INTO schedules (id, status, current_version, period_start, period_end, children) "
                "VALUES ('sch_test', 'draft', 1, '2026-12-26', '2026-12-27', '[]')"
            )
            raise RuntimeError("버전 기록 중 실패 (일부러 낸 오류)")
    except RuntimeError as e:
        print(f"예외 발생: {e}")

    with closing(connect(test_path)) as conn:
        count = conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0]
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    print(f"테이블: {tables}")
    print(f"롤백 후 schedules 행 수: {count} (0이면 정상)")
    os.remove(test_path)
