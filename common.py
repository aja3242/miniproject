# common.py - 모델 상수, LLM 생성 함수, 응답 텍스트 추출 (모든 모듈이 import)
from botocore.config import Config
from dotenv import load_dotenv
from langchain_aws import ChatBedrockConverse

load_dotenv()

# 실습 코드에서 쓴 모델 ID만 씁니다 (CLAUDE.md 규칙 2)
MODEL = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"        # 기본: 에이전트, 계획, 편성
LIGHT_MODEL = "us.anthropic.claude-haiku-4-5-20251001-v1:0"   # 가벼운 판별: 입력 가드레일
REGION = "us-east-1"


def get_text(message):
    """ChatBedrockConverse는 content를 블록 리스트로 주기도 하므로 텍스트만 모아 반환합니다."""
    content = message.content
    if isinstance(content, list):
        return "".join(block.get("text", "") for block in content if isinstance(block, dict))
    return content


def make_llm(model: str = MODEL) -> ChatBedrockConverse:
    """LLM을 만들어 돌려줍니다 (day6 final_scenario.py의 make_worker_llm 패턴).
    모듈 최상단에서 llm을 만들지 않고 이 함수를 불러, 임포트만으로 실제 모델이 생기지 않게 합니다.
    실습에 없는 config 인자: 7일치 활동 후보·시간표 JSON처럼 긴 응답은 botocore 기본 읽기 제한(60초)을
    넘겨 ReadTimeoutError가 나서, 읽기 제한을 늘리고 일시 오류는 재시도합니다."""
    return ChatBedrockConverse(model=model, region_name=REGION, temperature=0, config=BEDROCK_CONFIG)


BEDROCK_CONFIG = Config(read_timeout=300, connect_timeout=10, retries={"max_attempts": 3, "mode": "adaptive"})


if __name__ == "__main__":
    llm = make_llm()
    print(get_text(llm.invoke("주말에 아이와 할 수 있는 활동을 한 문장으로 추천해 주세요.")))
