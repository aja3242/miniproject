# agents/coach.py - 발달·교육 코치: 연령·목표·날씨에 맞는 활동을 근거 문서와 함께 고르고 부모 가이드를 붙임
from dotenv import load_dotenv
from langchain.agents import create_agent

from common import make_llm
from config import DOMAINS, SUBJECTS
from tools import retrieve_activities, get_child_memory

load_dotenv()

COACH_PROMPT = (
    "너는 발달·교육 코치 담당이다. 아이 연령과 키우고 싶은 영역, 날씨 조건에 맞는 활동 후보를 근거 문서로 고른다.\n"
    "[할 일]\n"
    "1. get_child_memory로 좋아한 활동과 빼야 할 활동을 먼저 확인한다.\n"
    "2. retrieve_activities로 활동 카드를 검색한다. 실내 전환 날은 indoor=true로 검색한다. "
    "필요하면 doc_type=dev_guide(발달 특징), curriculum(교과 연계)도 검색해 근거로 쓴다.\n"
    "3. 하루 활동 3~4개 기준으로 기간에 필요한 만큼 후보를 고르고, 후보마다 아래를 적는다.\n"
    "   activity_id | 활동명 | 실내/야외 | 소요 시간(분) | 참여 아이 id(형제 공동이면 모두) | "
    f"발달 영역 1~3개({', '.join(DOMAINS)} 중) | 교과 연계(초등만, {', '.join(SUBJECTS)} 중) | "
    "인용 [출처: 문서 > 섹션] 1개 이상 | 형제 역할(아이별 역할·난이도) | 부모 질문 2~3개 | 부모 팁 1개 | 준비물 | "
    "보호자 감독 필수 여부\n"
    "[규칙]\n"
    "- 마지막 답 하나에 후보 전체를 빠짐없이 적는다. 다음 담당은 마지막 답만 받으므로 '위 후보', '앞에서 말한' 처럼 "
    "이전 메시지를 가리키지 않는다.\n"
    "- 인용은 retrieve_activities 결과에 실제로 나온 '[출처: ...]' 문구를 글자 그대로 옮긴다. 지어내지 않는다.\n"
    "- 활동은 활동 카드에 있는 것만 고르고 activity_id를 그대로 쓴다. 대상 연령이 가장 어린 참여 아이에게 맞아야 한다.\n"
    "- 형제가 나이 차이가 크면 공동 활동에 역할·난이도를 나누고, 어린 아이 낮잠 시간용 큰 아이 개별 활동도 1개 고른다.\n"
    "- 좋아한 활동과 같은 영역을 우선하고, 빼야 할 활동은 고르지 않는다.\n"
    "- 아이 관심사는 질문에 단어를 끼워 넣는 대신 내용이 관심사와 맞는 활동 카드를 2개 이상 골라 반영한다.\n"
    "- 대상 연령에 권장 범위가 따로 있으면 가장 어린 참여 아이가 그 권장 범위 안에 있어야 한다.\n"
    "- 질문·팁은 관심사에 맞춰 바꿀 수 있지만, 문서에 없는 발달 특징('n개월이면 ~한다')·효과·연령 정보는 지어내지 않는다.\n"
    "- 날씨 조사나 시간 배치는 하지 않는다. 담당 범위 밖 요청에는 '담당 범위가 아닙니다'라고 답한다."
)


def make_coach(llm=None):
    return create_agent(llm or make_llm(), [retrieve_activities, get_child_memory],
                        system_prompt=COACH_PROMPT, name="coach")


if __name__ == "__main__":
    from datetime import date, timedelta
    from langchain_core.messages import HumanMessage
    from agents.context import make_run_config, request_context
    from agents.recorder import ToolRecorder
    from common import get_text

    # 교육용 더미 데이터: 3세·8세 형제
    kids = [{"id": "child_demo3", "name": "김하늘", "birth_ym": "2023-05", "interests": ["공룡"],
             "goal_domains": ["의사소통"], "routine": None},
            {"id": "child_demo8", "name": "김바다", "birth_ym": "2018-03", "interests": ["과학"],
             "goal_domains": ["자연탐구"], "routine": None}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 40}
    sat = date.today() + timedelta(days=(5 - date.today().weekday()) % 7)
    rec = ToolRecorder()
    cfg = make_run_config(kids, family, "coach-demo", callbacks=[rec])
    ctx = request_context("", sat.isoformat(), sat.isoformat(), cfg["configurable"]["children"], family)
    msg = ctx + "\n\n[장소·날씨 담당 보고] 미세먼지 나쁨으로 실내 전환.\n활동 후보를 골라라."
    result = make_coach().invoke({"messages": [HumanMessage(msg)]}, cfg)
    print(get_text(result["messages"][-1])[:2500])
    print("\n호출한 도구:", rec.tools)
    print("검색된 인용 키:", sorted(rec.cites)[:8])
