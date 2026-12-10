# build_chroma.py - docs/ 4종을 섹션 단위로 나눠 메타데이터를 붙이고 ./chroma_db 를 만드는 스크립트
"""실행: python build_chroma.py   (문서를 고쳤을 때만 다시 실행합니다)

day6_practice/build_chroma.py의 FILE_META + TextLoader + Chroma.from_documents 구조에
day2_practive/chunking_md.py의 MarkdownHeaderTextSplitter(헤더 기준 분할)를 결합했습니다.
섹션 하나가 청크 하나이자 인용 단위(`문서명 > 섹션`)가 되도록, 글자 수 기준 분할은 쓰지 않습니다.
"""
import re
import shutil
from dotenv import load_dotenv
from langchain_aws import BedrockEmbeddings
from langchain_chroma import Chroma
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter

from config import CHROMA_DIR, CHROMA_COLLECTION

load_dotenv()

# ---------- 1) 파일별 메타데이터 (교육용 더미 데이터) ----------
FILE_META = {
    "docs/dev_guide.md":      {"doc": "연령별 발달 가이드", "doc_type": "dev_guide"},
    "docs/curriculum.md":     {"doc": "누리과정·교과 연계", "doc_type": "curriculum"},
    "docs/activity_cards.md": {"doc": "활동 카드", "doc_type": "activity"},
    "docs/safety_guide.md":   {"doc": "안전 기준", "doc_type": "safety"},
}

HEADERS = [("#", "title"), ("##", "section")]

# 카드 본문의 "- 항목: 값" 줄 중 메타데이터로 올릴 항목
CARD_FIELDS = {
    "장소": "place",
    "날씨": "weather",
    "발달 영역": "domains",
    "교과 연계": "subjects",
    "소요 시간": "duration_text",
    "보호자 감독": "supervision",
}


# ---------- 2) 본문 파싱 ----------
def parse_fields(text: str) -> dict:
    """'- 항목: 값' 형식의 줄을 딕셔너리로 모읍니다."""
    fields = {}
    for line in text.splitlines():
        m = re.match(r"^-\s*([^:]+):\s*(.+)$", line.strip())
        if m:
            fields[m.group(1).strip()] = m.group(2).strip()
    return fields


def parse_age_range(value: str) -> tuple[int, int]:
    """'2~7세 (권장 3~6세)'처럼 쓴 값에서 첫 범위를 (최소, 최대) 나이로 꺼냅니다."""
    m = re.search(r"(\d+)\s*~\s*(\d+)\s*세", value)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)\s*세", value)
    if m:
        return int(m.group(1)), int(m.group(1))
    return 0, 10


def section_metadata(section: str, text: str, base: dict) -> dict:
    """섹션 하나의 메타데이터를 만듭니다. Chroma 메타데이터는 스칼라만 받으므로
    목록은 쉼표로 이은 문자열로 저장합니다."""
    fields = parse_fields(text)
    min_age, max_age = parse_age_range(fields.get("대상 연령", "0~10세"))
    meta = {
        **base,
        "section": section,
        "cite": f"{base['doc']} > {section}",   # 인용 단위 (SERVICE.md 3.3)
        "min_age": min_age,
        "max_age": max_age,
    }
    # '0~2세 (권장 0~1세)'처럼 권장 범위가 따로 있으면 그 상한을 둡니다 (없으면 대상 연령 상한과 같음, SERVICE.md 3.8)
    rec = re.search(r"권장\s*(\d+)\s*~\s*(\d+)\s*세", fields.get("대상 연령", ""))
    meta["rec_max_age"] = int(rec.group(2)) if rec else max_age
    if base["doc_type"] == "activity":
        m = re.match(r"^(act_\d+)\s+(.+)$", section)
        meta["activity_id"] = m.group(1) if m else ""
        meta["activity_name"] = m.group(2) if m else section
        for label, key in CARD_FIELDS.items():
            meta[key] = fields.get(label, "")
        meta["indoor"] = "실내" in meta["place"]
        meta["outing"] = "외출" in meta["place"]
        duration = re.search(r"(\d+)", meta["duration_text"])
        meta["duration"] = int(duration.group(1)) if duration else 60
    return meta


# ---------- 3) 청크 만들기 ----------
def load_chunks() -> list[Document]:
    """문서 4종을 섹션 단위 청크로 나누고 메타데이터를 붙입니다. 섹션이 없는 머리말은 뺍니다."""
    splitter = MarkdownHeaderTextSplitter(headers_to_split_on=HEADERS)
    chunks = []
    for path, base in FILE_META.items():
        docs = TextLoader(path, encoding="utf-8").load()
        for c in splitter.split_text(docs[0].page_content):
            section = c.metadata.get("section")
            if not section:
                continue
            meta = section_metadata(section, c.page_content, base)
            meta["source"] = path
            # 헤더는 분할하면서 본문에서 빠지므로, 검색 품질을 위해 본문 앞에 다시 붙입니다
            content = f"[{meta['cite']}]\n{c.page_content}"
            chunks.append(Document(page_content=content, metadata=meta))
    return chunks


if __name__ == "__main__":
    chunks = load_chunks()
    by_type = {}
    for c in chunks:
        by_type[c.metadata["doc_type"]] = by_type.get(c.metadata["doc_type"], 0) + 1
    print(f"청크 수: {len(chunks)}  {by_type}")

    card_ids = [c.metadata["activity_id"] for c in chunks if c.metadata["doc_type"] == "activity"]
    card_headers = len(re.findall(r"^## act_\d+", open("docs/activity_cards.md", encoding="utf-8").read(), re.M))
    print(f"활동 카드 헤더 {card_headers}개 / 카드 청크 {len(card_ids)}개 / 중복 ID {len(card_ids) - len(set(card_ids))}개")

    # 같은 폴더에 from_documents를 다시 하면 청크가 중복으로 쌓이므로 기존 DB를 지우고 새로 만듭니다
    shutil.rmtree(CHROMA_DIR, ignore_errors=True)
    embeddings = BedrockEmbeddings(
        model_id="amazon.titan-embed-text-v2:0",
        region_name="us-east-1",
    )
    db = Chroma.from_documents(
        documents=chunks,
        embedding=embeddings,
        collection_name=CHROMA_COLLECTION,
        persist_directory=CHROMA_DIR,
    )
    print(f"적재 완료: {db._collection.count()}개 청크")
