# search.py - 행사·장소 웹 검색 인터페이스: DuckDuckGo 구현, 평가용 고정 결과, 개인정보 검사와 재시도
"""검색 제공자는 인터페이스 뒤에 두어 바꿔 끼울 수 있게 합니다 (SERVICE.md 3.12).
실습 코드에는 웹 검색 도구가 없어 ddgs 패키지를 직접 씁니다 (SERVICE.md 3.2 근거로 추가한 패키지)."""
import time

from dotenv import load_dotenv
from pydantic import BaseModel

from config import EXTERNAL_TIMEOUT_SEC, SEARCH_MAX_RESULTS, SEARCH_RETRIES, SEARCH_RETRY_DELAY_SEC
from safety import check_outbound, log_external

load_dotenv()


# ---------- 1) 결과 모델 ----------
class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str = ""


class SearchOutcome(BaseModel):
    ok: bool
    results: list[SearchResult] = []
    message: str = ""        # 실패·차단 때 화면에 보여 줄 안내
    attempts: int = 0        # 실제 외부 호출 횟수 (평가 리포트의 검색 성공 여부 기록용)


# ---------- 2) 검색 제공자 ----------
class SearchProvider:
    """검색 제공자 인터페이스. search()는 실패하면 예외를 던집니다."""
    name = "base"

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        raise NotImplementedError


class DuckDuckGoSearch(SearchProvider):
    """ddgs 메타검색. DuckDuckGo 단독 백엔드는 자주 시간 초과(2026-12-09 측정 0/3)라서
    backend="auto"로 막히면 다른 키 없는 엔진으로 넘어가게 합니다 (사용자 결정, SERVICE.md 6장)."""
    name = "ddgs"

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        from ddgs import DDGS     # 평가에서 고정 결과만 쓸 때는 불러오지 않습니다
        rows = DDGS(timeout=EXTERNAL_TIMEOUT_SEC).text(query, region="kr-kr", max_results=max_results,
                                                       backend="auto")
        return [SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
                for r in rows if r.get("href", "").startswith("http")]


class FixedSearch(SearchProvider):
    """평가 전용 고정 결과 주입 지점 (인젝션 문항, 차단 재현). 앱 화면에서는 쓰지 않습니다."""
    name = "fixed"

    def __init__(self, results: list[SearchResult] | None = None, fail: bool = False):
        self.results, self.fail = results or [], fail

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        if self.fail:
            raise RuntimeError("평가용 검색 실패 재현")
        return self.results[:max_results]


_provider: SearchProvider = DuckDuckGoSearch()


def set_provider(provider: SearchProvider) -> SearchProvider:
    """검색 제공자를 바꿉니다 (평가용). 이전 제공자를 돌려줘 되돌릴 수 있게 합니다."""
    global _provider
    previous, _provider = _provider, provider
    return previous


# ---------- 3) 검색 실행 ----------
def search_events(query: str, children: list[dict] | None = None,
                  max_results: int = SEARCH_MAX_RESULTS) -> SearchOutcome:
    """검색 직전에 아이 이름·생년월을 검사하고, 실패하면 정해진 횟수만큼 재시도합니다."""
    blocked, reason = check_outbound(query, children or [])
    if blocked:
        return SearchOutcome(ok=False, message=f"행사 검색 차단: {reason}")
    attempts = 0
    for attempt in range(SEARCH_RETRIES + 1):
        attempts += 1
        log_external(f"search:{_provider.name}", query)
        try:
            results = _provider.search(query, max_results)
            return SearchOutcome(ok=True, results=results, attempts=attempts,
                                 message="" if results else "검색 결과 없음")
        except Exception as e:
            # 외부 실패 정책: 더미로 채우지 않고, 재시도 뒤에도 실패하면 안내만 돌려줍니다
            print(f"[search] 검색 실패 ({attempt + 1}회차): {e}")
            if attempt < SEARCH_RETRIES:
                time.sleep(SEARCH_RETRY_DELAY_SEC)
    return SearchOutcome(ok=False, attempts=attempts,
                         message="행사 검색 실패: 행사 정보 없이 활동 카드로만 계획합니다.")


if __name__ == "__main__":
    out = search_events("성남 분당 유아 체험 12월")
    print(f"성공={out.ok}, 호출 {out.attempts}회, {len(out.results)}건")
    for r in out.results[:3]:
        print(f"  - {r.title} | {r.url}")

    print("개인정보 차단:", search_events("하늘이 2023년 5월생 체험", [{"name": "하늘", "birth_ym": "2023-05"}]).message)

    old = set_provider(FixedSearch(fail=True))
    out = search_events("성남 유아 체험")
    print(f"실패 재현: 성공={out.ok}, 호출 {out.attempts}회, 안내='{out.message}'")
    set_provider(old)
