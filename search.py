# search.py - 행사·장소 웹 검색 인터페이스: Tavily 기본 + DuckDuckGo 예비, 평가용 고정 결과, 개인정보 검사와 재시도
"""검색 제공자는 인터페이스 뒤에 두어 바꿔 끼울 수 있게 합니다 (SERVICE.md 3.12).
기본은 Tavily, 키가 없거나 실패·결과 없음이면 ddgs로 넘어갑니다 (2026-12-10 사용자 결정, SERVICE.md 6장).
실습 코드에는 웹 검색 도구가 없어 langchain-tavily와 ddgs 패키지를 직접 씁니다 (SERVICE.md 5장 근거로 추가)."""
import os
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
    provider: str = ""       # 결과를 준 검색엔진 (tavily / ddgs / fixed, 평가 리포트 기록용)


# ---------- 2) 검색 제공자 ----------
class SearchProvider:
    """검색 제공자 인터페이스. search()는 실패하면 예외를 던집니다."""
    name = "base"
    retries = 0              # 이 제공자에서 실패 시 다시 시도할 횟수

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        raise NotImplementedError


class TavilySearch(SearchProvider):
    """Tavily 검색 API (langchain-tavily). 키는 .env의 TAVILY_API_KEY에서 읽습니다.
    실패하면 바로 예비 검색으로 넘어가므로 자체 재시도는 하지 않습니다 (크레딧 절약)."""
    name = "tavily"

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        from langchain_tavily import TavilySearch as TavilyTool   # 키가 없을 때는 불러오지 않습니다
        data = TavilyTool(max_results=max_results, topic="general", search_depth="basic").invoke({"query": query})
        # 크레딧 소진·키 오류는 예외 대신 문자열이나 error 키로 돌아올 수 있어 예외로 바꿉니다
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError(f"Tavily 오류: {str(data.get('error') if isinstance(data, dict) else data)[:120]}")
        return [SearchResult(title=r.get("title", ""), url=r.get("url", ""), snippet=r.get("content", ""))
                for r in data.get("results", []) if r.get("url", "").startswith("http")]


class DuckDuckGoSearch(SearchProvider):
    """ddgs 메타검색 (예비). DuckDuckGo 단독 백엔드는 자주 시간 초과(2026-12-09 측정 0/3)라서
    backend="auto"로 막히면 다른 키 없는 엔진으로 넘어가게 합니다 (사용자 결정, SERVICE.md 6장)."""
    name = "ddgs"
    retries = SEARCH_RETRIES

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        from ddgs import DDGS     # 평가에서 고정 결과만 쓸 때는 불러오지 않습니다
        rows = DDGS(timeout=EXTERNAL_TIMEOUT_SEC).text(query, region="kr-kr", max_results=max_results,
                                                       backend="auto")
        return [SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
                for r in rows if r.get("href", "").startswith("http")]


class FixedSearch(SearchProvider):
    """평가 전용 고정 결과 주입 지점 (인젝션 문항, 차단 재현). 앱 화면에서는 쓰지 않습니다."""
    name = "fixed"
    retries = SEARCH_RETRIES

    def __init__(self, results: list[SearchResult] | None = None, fail: bool = False):
        self.results, self.fail = results or [], fail

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        if self.fail:
            raise RuntimeError("평가용 검색 실패 재현")
        return self.results[:max_results]


def default_providers() -> list[SearchProvider]:
    """Tavily 키가 있으면 Tavily → ddgs, 없으면 ddgs만 씁니다."""
    return ([TavilySearch()] if os.getenv("TAVILY_API_KEY") else []) + [DuckDuckGoSearch()]


_providers: list[SearchProvider] = default_providers()


def set_provider(provider: SearchProvider | list[SearchProvider]) -> list[SearchProvider]:
    """검색 제공자를 바꿉니다 (평가용 고정 결과 주입). 이전 목록을 돌려줘 되돌릴 수 있게 합니다."""
    global _providers
    previous, _providers = _providers, (list(provider) if isinstance(provider, list) else [provider])
    return previous


# ---------- 3) 검색 실행 ----------
def search_events(query: str, children: list[dict] | None = None,
                  max_results: int = SEARCH_MAX_RESULTS) -> SearchOutcome:
    """검색 직전에 아이 이름·생년월을 검사하고, 제공자 순서대로(기본 → 예비) 시도합니다."""
    # 개인정보 검사는 제공자와 상관없이 외부로 보내기 전에 한 번 합니다 (두 제공자 모두에 적용)
    blocked, reason = check_outbound(query, children or [])
    if blocked:
        return SearchOutcome(ok=False, message=f"행사 검색 차단: {reason}")
    attempts, empty_from = 0, ""
    for provider in _providers:
        for attempt in range(provider.retries + 1):
            attempts += 1
            log_external(f"search:{provider.name}", query)
            try:
                results = provider.search(query, max_results)
            except Exception as e:
                # 외부 실패 정책: 더미로 채우지 않고 같은 제공자 재시도 → 다음 제공자 → 안내 순서로 갑니다
                print(f"[search] {provider.name} 검색 실패 ({attempt + 1}회차): {str(e)[:150]}")
                if attempt < provider.retries:
                    time.sleep(SEARCH_RETRY_DELAY_SEC)
                continue
            if results:
                return SearchOutcome(ok=True, results=results, attempts=attempts, provider=provider.name)
            # 결과 0건은 실패가 아니지만 예비 제공자가 찾을 수 있어 다음으로 넘어갑니다
            print(f"[search] {provider.name} 결과 없음, 다음 제공자로")
            empty_from = empty_from or provider.name
            break
    if empty_from:
        return SearchOutcome(ok=True, attempts=attempts, provider=empty_from, message="검색 결과 없음")
    return SearchOutcome(ok=False, attempts=attempts,
                         message="행사 검색 실패: 행사 정보 없이 활동 카드로만 계획합니다.")


if __name__ == "__main__":
    print("제공자 순서:", [p.name for p in _providers])
    out = search_events("성남 분당 유아 체험 12월")
    print(f"기본: 성공={out.ok}, 제공자={out.provider}, 호출 {out.attempts}회, {len(out.results)}건")
    for r in out.results[:3]:
        print(f"  - {r.title} | {r.url}")

    class BrokenTavily(TavilySearch):
        """키 없음·크레딧 소진 재현용 (자체 점검 전용)."""
        def search(self, query: str, max_results: int) -> list[SearchResult]:
            raise RuntimeError("키 없음·크레딧 소진 재현")

    old = set_provider([BrokenTavily(), DuckDuckGoSearch()])
    out = search_events("성남 분당 유아 체험 12월")
    print(f"Tavily 실패 → 예비: 성공={out.ok}, 제공자={out.provider}, 호출 {out.attempts}회, {len(out.results)}건")
    set_provider(old)

    print("개인정보 차단:", search_events("하늘이 2023년 5월생 체험", [{"name": "하늘", "birth_ym": "2023-05"}]).message)

    old = set_provider(FixedSearch(fail=True))
    out = search_events("성남 유아 체험")
    print(f"실패 재현: 성공={out.ok}, 호출 {out.attempts}회, 안내='{out.message}'")
    set_provider(old)
