# rag.py - Chroma 검색: 연령·문서 종류·실내 여부 메타데이터 필터 + 유사도 검색
import threading
from functools import lru_cache

from dotenv import load_dotenv
from langchain_aws import BedrockEmbeddings
from langchain_chroma import Chroma
from langchain_core.documents import Document

from config import CHROMA_DIR, CHROMA_COLLECTION

load_dotenv()


# ---------- 1) 벡터 DB 열기 (day2_practive/load_db.py 방식) ----------
_DB_LOCK = threading.Lock()


def get_db() -> Chroma:
    """적재된 chroma_db를 엽니다. 처음 부를 때 한 번만 만들어 재사용합니다.
    에이전트가 도구를 동시에 여러 번 부르면 스레드 여러 개가 Chroma 클라이언트를 동시에 만들다
    'Could not connect to tenant' 오류가 나므로 잠금으로 한 번만 열게 합니다."""
    with _DB_LOCK:
        return _open_db()


@lru_cache(maxsize=1)
def _open_db() -> Chroma:
    embeddings = BedrockEmbeddings(
        model_id="amazon.titan-embed-text-v2:0",
        region_name="us-east-1",
    )
    return Chroma(
        collection_name=CHROMA_COLLECTION,
        embedding_function=embeddings,     # 질문을 임베딩할 때 필요하므로 여전히 지정
        persist_directory=CHROMA_DIR,
    )


# ---------- 2) 필터 조립 ----------
def build_filter(youngest_age: int | None = None,
                 doc_types: list[str] | None = None,
                 indoor: bool | None = None) -> dict | None:
    """Chroma where 필터를 만듭니다. 조건이 2개 이상이면 $and로 묶어야 합니다.
    연령 조건은 '가장 어린 아이가 대상 연령 안에 드는가'입니다 (SERVICE.md 3.2: 가장 어린 아이 기준)."""
    conditions = []
    if youngest_age is not None:
        conditions.append({"min_age": {"$lte": youngest_age}})
        conditions.append({"max_age": {"$gte": youngest_age}})
    if doc_types:
        conditions.append({"doc_type": {"$in": doc_types}})
    if indoor is not None:
        conditions.append({"indoor": indoor})
    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


# ---------- 3) 검색 ----------
def search(query: str, youngest_age: int | None = None, doc_types: list[str] | None = None,
           indoor: bool | None = None, k: int = 4) -> list[Document]:
    """조건에 맞는 섹션을 유사도 순으로 k개 돌려줍니다."""
    search_kwargs = {"k": k}
    where = build_filter(youngest_age, doc_types, indoor)
    if where:
        search_kwargs["filter"] = where
    return get_db().as_retriever(search_kwargs=search_kwargs).invoke(query)


def format_docs(docs: list[Document]) -> str:
    """검색 결과를 '[출처: 문서 > 섹션]' 머리말이 붙은 문자열로 만듭니다 (day6 final_scenario.py 형식).
    본문 첫 줄에 이미 같은 인용 표시가 있어 중복되지 않게 뺍니다."""
    if not docs:
        return "관련 문서를 찾지 못했습니다."
    parts = []
    for d in docs:
        body = d.page_content.split("\n", 1)[-1]
        parts.append(f"[출처: {d.metadata.get('cite', '알 수 없음')}]\n{body}")
    return "\n\n".join(parts)


def cites_of(docs: list[Document]) -> list[str]:
    """검색된 섹션의 인용 키 목록 (근거 인용 검증에서 사용, PLAN P4-5)."""
    return [d.metadata.get("cite", "") for d in docs]


if __name__ == "__main__":
    print("=== 완료 확인: '3세 비 오는 날 실내 놀이' (3세 기준, 활동 카드) ===")
    for indoor in [None, True]:
        hits = search("3세 비 오는 날 실내 놀이", youngest_age=3, doc_types=["activity"], indoor=indoor, k=3)
        label = "실내 필터 없음" if indoor is None else "실내 필터"
        print(f"\n[{label}]")
        for h in hits:
            m = h.metadata
            print(f"  {m['cite']} | {m['min_age']}~{m['max_age']}세 | {m['place']}")

    print("\n=== 발달 가이드 검색: '2살 집중 시간' (2세) ===")
    hits = search("2살 아이 집중 시간과 낮잠", youngest_age=2, doc_types=["dev_guide"], k=2)
    print(format_docs(hits)[:300])

    print("\n=== 0세 기준 필터: 활동 카드 ===")
    hits = search("집에서 하는 놀이", youngest_age=0, doc_types=["activity"], k=5)
    print("  " + ", ".join(f"{h.metadata['activity_id']}({h.metadata['min_age']}~{h.metadata['max_age']})" for h in hits))
