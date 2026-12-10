# config.py - SERVICE.md의 확정 값(2026-12-09 일괄 확정)과 고정 설정을 한곳에 모은 상수 모음
"""값을 바꿀 때는 여기만 고치고, SERVICE.md의 해당 항목도 함께 고칩니다 (CLAUDE.md 규칙 4)."""

# ---------- 1) 저장 경로 ----------
APP_DB_PATH = "app.sqlite"                # 프로필, 가족 설정, 스케줄 버전, 후기 원본
CHECKPOINT_DB_PATH = "checkpoints.sqlite" # 그래프 체크포인트 (SqliteSaver)
STORE_DB_PATH = "store.sqlite"            # 장기 기억 (SqliteStore)
CHROMA_DIR = "./chroma_db"
CHROMA_COLLECTION = "kid_schedule_docs"
SAFETY_RULES_PATH = "data/safety_rules.json"
GUARD_LOG_PATH = "guard_audit.log"        # 차단 사유 내부 기록 (사용자에게 노출 금지)
EXTERNAL_LOG_PATH = "external_requests.log"  # 외부로 나간 요청 기록 (평가의 개인정보 검사용)

# ---------- 2) 연령대와 기본 일과 (SERVICE.md 3.1) ----------
# 연령대 키: (최소 나이, 최대 나이) - 만 나이 기준, 양 끝 포함
AGE_BANDS = {
    "0~1세": (0, 1),
    "2~3세": (2, 3),
    "4~7세": (4, 7),
    "8~10세": (8, 10),
}

# 기본 일과: 프로필에서 고칠 수 있는 기본값. 시각은 "HH:MM" 문자열
DEFAULT_ROUTINES = {
    "0~1세": {
        "wake": "07:00",
        "meals": [("08:00", "08:30"), ("12:00", "12:30"), ("18:00", "18:30")],
        "naps": [("09:30", "10:30"), ("13:30", "15:30")],
        "bedtime": "19:30",
        "note": "간식·수유는 활동 사이에 수시로",
    },
    "2~3세": {
        "wake": "07:30",
        "meals": [("08:00", "08:30"), ("12:00", "12:30"), ("18:00", "18:30")],
        "naps": [("13:00", "15:00")],
        "bedtime": "20:00",
        "note": "",
    },
    "4~7세": {
        "wake": "07:30",
        "meals": [("08:00", "08:30"), ("12:00", "12:30"), ("18:00", "18:30")],
        "naps": [("13:00", "14:00")],   # 선택: 프로필에서 끌 수 있음
        "bedtime": "21:00",
        "note": "낮잠은 선택",
    },
    "8~10세": {
        "wake": "07:30",
        "meals": [("08:00", "08:30"), ("12:00", "12:30"), ("18:00", "18:30")],
        "naps": [],
        "bedtime": "21:30",
        "note": "",
    },
}

# ---------- 3) 스케줄 생성 (SERVICE.md 3.2) ----------
SLOT_MINUTES = 30
ACTIVITY_MIN_MINUTES = 30
ACTIVITY_MAX_MINUTES = 120
DAY_START = "08:00"
DAY_END = "20:00"
DETAIL_THRESHOLD_DAYS = 7      # 이 일수 이하면 바로 일별 시간표, 넘으면 주간 테마 계획부터
MAX_REGEN_ATTEMPTS = 2         # 규칙 검사 실패 시 재생성 횟수

# ---------- 4) 날씨 (SERVICE.md 3.2) ----------
FORECAST_MAX_DAYS = 16         # Open-Meteo 예보 최대 범위
AIR_FORECAST_MAX_DAYS = 7      # Open-Meteo Air Quality 요청 최대 범위 (실제 값은 약 5일치만 채워짐, 2026-12-09 확인)
RAIN_PROB_INDOOR = 60          # 강수확률 이 값 이상이면 야외 → 실내
HOT_TMAX_INDOOR = 33           # 최고기온 이 값 이상이면 야외 → 실내
COLD_TMIN_INDOOR = -5          # 최저기온 이 값 이하이면 야외 → 실내
PM10_BAD = 81                  # PM10(㎍/㎥) 이 값 이상이면 '나쁨' → 야외 → 실내 (환경부 예보 등급)
PM25_BAD = 36                  # PM2.5(㎍/㎥) 이 값 이상이면 '나쁨' → 야외 → 실내

# ---------- 5) 외부 호출 (SERVICE.md 3.8) ----------
EXTERNAL_TIMEOUT_SEC = 10
SEARCH_MAX_RESULTS = 5
SEARCH_RETRIES = 1             # DuckDuckGo 실패 시 재시도 횟수
SEARCH_RETRY_DELAY_SEC = 2
# 요청에 이 말이 있는데 최종 시간표에 행사가 없으면 '맞는 행사 없음' 안내를 붙입니다 (SERVICE.md 3.8, 2026-12-10)
EVENT_REQUEST_WORDS = ["행사", "공연", "축제", "전시", "체험", "박람회", "인형극", "뮤지컬", "외출", "나들이", "나가"]
EVENT_NOTICE = "방문 전 운영 여부·예약을 확인하세요"
TRAVEL_NOTICE = "편도 최대 {minutes}분 기준, 실제 이동 시간 확인 필요"

# ---------- 6) 입력 제한 (SERVICE.md 3.8) ----------
MIN_DAYS = 1
MAX_DAYS = 42
MAX_CHILDREN = 3
MAX_REQUEST_CHARS = 500
MAX_EDIT_CHARS = 300
MAX_REVIEW_MEMO_CHARS = 200

# ---------- 7) 발달 영역과 교과 태그 (SERVICE.md 3.3) ----------
DOMAINS = ["신체운동·건강", "의사소통", "사회관계", "예술경험", "자연탐구", "기본생활"]
# 1~2학년 통합교과 + 3~4학년 교과 (docs/curriculum.md)
SUBJECTS = ["국어", "수학", "바른 생활", "슬기로운 생활", "즐거운 생활", "안전한 생활",
            "사회", "과학", "체육", "음악", "미술", "도덕"]

# ---------- 8) 후기 반영 (SERVICE.md 3.6) ----------
REVIEW_LIKE_MIN_STARS = 4      # 이 별점 이상이면 선호
REVIEW_DISLIKE_MAX_STARS = 2   # 이 별점 이하이면 비선호
DISLIKE_EXCLUDE_DAYS = 14      # 비선호 활동을 추천하지 않는 기간
REACTIONS = ["좋아함", "보통", "싫어함"]

# ---------- 9) 화면 문구 (SERVICE.md 5장) ----------
DISCLAIMER = "교육용 예시 자료 기반, 전문가 조언을 대신하지 않음"


def age_band(age: int) -> str:
    """만 나이를 연령대 키로 바꿉니다. 범위 밖이면 가장 가까운 연령대를 돌려줍니다."""
    for band, (low, high) in AGE_BANDS.items():
        if low <= age <= high:
            return band
    return "0~1세" if age < 0 else "8~10세"


if __name__ == "__main__":
    for a in [0, 3, 5, 9, 12]:
        print(f"{a}세 -> {age_band(a)}, 낮잠 {DEFAULT_ROUTINES[age_band(a)]['naps']}")
