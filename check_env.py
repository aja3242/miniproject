# check_env.py - 자격 증명 로드와 Bedrock 호출 확인 (day1_practice/check_credentials.py 방식)
import os
from dotenv import load_dotenv

load_dotenv()  # .env 파일의 내용을 환경변수로 읽어 들입니다


def check_credentials() -> bool:
    """AWS 자격 증명이 환경변수로 로드됐는지 확인합니다."""
    key = os.getenv("AWS_ACCESS_KEY_ID")
    if key:
        # 키 전체를 출력하면 안 되므로 앞 4자리만 확인합니다
        print(f"[OK] AWS_ACCESS_KEY_ID 로드됨: {key[:4]}...")
        return True
    print("[실패] AWS_ACCESS_KEY_ID 가 없습니다. .env 파일 위치와 내용을 확인하세요.")
    return False


def check_bedrock() -> bool:
    """Bedrock 모델을 한 번 호출해 응답을 받는지 확인합니다."""
    from common import make_llm, get_text, LIGHT_MODEL

    try:
        answer = get_text(make_llm(LIGHT_MODEL).invoke("한 문장으로 인사해 주세요."))
        print(f"[OK] Bedrock 응답: {answer[:80]}")
        return True
    except Exception as e:
        print(f"[실패] Bedrock 호출 오류: {e}")
        return False


if __name__ == "__main__":
    if check_credentials():
        check_bedrock()
