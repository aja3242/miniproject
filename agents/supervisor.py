# agents/supervisor.py - 하위 에이전트 3개를 묶는 Supervisor (생성 모드·수정 모드)
"""day6 final_scenario.py의 create_supervisor([...], model=..., prompt=...) + .compile() 차용.
하위 에이전트는 handoff 때 지금까지의 메시지 전체(요청 맥락, 앞 담당의 보고)를 받습니다."""
from dotenv import load_dotenv
from langgraph_supervisor import create_supervisor

from agents.coach import make_coach
from agents.composer import make_composer
from agents.scout import make_scout
from common import make_llm

load_dotenv()

GENERATE_PROMPT = (
    "너는 아이 주말·방학 스케줄 팀의 Supervisor다. 직접 답을 만들지 말고 담당 Agent에게 일을 넘긴다.\n"
    "[배분 기준]\n"
    "- 날짜별 날씨·미세먼지, 지역 행사·장소 조사는 scout\n"
    "- 연령·발달 목표·날씨에 맞는 활동 후보와 근거 인용, 부모 가이드는 coach\n"
    "- 고정 일과와 활동 후보를 30분 슬롯 시간표 JSON으로 배치하고 규칙 검사를 통과시키는 일은 composer\n"
    "[규칙]\n"
    "- 반드시 scout → coach → composer 순서로 한 번씩 넘긴다. 앞 담당의 보고가 다음 담당의 입력이다.\n"
    "- coach에게 넘길 때는 scout의 날짜별 실내 전환 결과를 반영하라고 알린다.\n"
    "- coach의 마지막 보고에 후보 목록(activity_id와 [출처: ...])이 없으면 composer로 넘기지 말고 coach에게 "
    "후보 전체를 다시 적어 달라고 한 번 더 넘긴다.\n"
    "- composer가 검사 결과('검사 통과' 또는 남은 문제)를 답하면 더 넘기지 말고 끝낸다. 마지막 답은 '시간표 작성 완료' 한 줄만 쓴다.\n"
    "- 아이 이름·생년월은 다루지 않는다. 담당 범위 밖 요청(스케줄과 무관한 질문)에는 '담당 범위가 아닙니다'라고 답한다."
)

EDIT_PROMPT = (
    "너는 아이 스케줄 수정 요청을 처리하는 Supervisor다. 직접 답을 만들지 말고 담당 Agent에게 일을 넘긴다.\n"
    "[배분 기준]\n"
    "- 날씨·장소 관련 수정(실내로 바꾸기, 행사 찾기)은 scout로 조건을 확인한 뒤 coach → composer\n"
    "- 활동 교체(다른 활동으로, 더 쉬운 활동으로)는 coach가 후보를 고르고 composer가 반영\n"
    "- 시간 조정(시간 옮기기, 늘리기·줄이기, 낮잠 시간 변경 반영)은 composer가 바로 맡는다\n"
    "[규칙]\n"
    "- 요청과 관련된 슬롯만 바꾼다. 시간표 전체를 다시 짜지 않는다.\n"
    "- composer는 바꿀 슬롯마다 변경 후 슬롯 JSON과 사유를 낸다. composer가 끝나면 더 넘기지 말고 '변경안 작성 완료' 한 줄로 끝낸다.\n"
    "- 고정 일과(식사·낮잠) 슬롯은 바꾸지 않는다. 담당 범위 밖 요청에는 '담당 범위가 아닙니다'라고 답한다."
)


def make_supervisor(mode: str = "generate", llm=None):
    """mode: generate(새 시간표) | edit(슬롯 변경안). llm을 주면 하위 에이전트와 Supervisor가 같은 모델을 씁니다."""
    agents = [make_scout(llm), make_coach(llm), make_composer(llm)]
    prompt = GENERATE_PROMPT if mode == "generate" else EDIT_PROMPT
    return create_supervisor(agents, model=llm or make_llm(), prompt=prompt).compile(name=f"supervisor_{mode}")


def last_agent_text(messages: list, name: str) -> str:
    """Supervisor 결과 메시지 중 특정 담당(name)의 마지막 보고 텍스트.
    handoff로 돌아갈 때 붙는 'Transferring back to ...' 메시지는 보고가 아니므로 건너뜁니다."""
    from common import get_text
    for m in reversed(messages):
        if getattr(m, "name", None) == name and getattr(m, "type", "") == "ai":
            text = get_text(m)
            if text and not text.startswith("Transferring back"):
                return text
    return ""


if __name__ == "__main__":
    from datetime import date, timedelta
    from langchain_core.messages import HumanMessage
    from agents.context import make_run_config, request_context
    from agents.recorder import ToolRecorder

    # 교육용 더미 데이터: 3세 아이와 주말 2일
    kids = [{"id": "child_demo3", "name": "김하늘", "birth_ym": "2023-05", "interests": ["공룡", "그림"],
             "goal_domains": ["의사소통"], "routine": None}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 40, "preference": "상관없음"}
    sat = date.today() + timedelta(days=(5 - date.today().weekday()) % 7)
    start, end = sat.isoformat(), (sat + timedelta(days=1)).isoformat()
    rec = ToolRecorder()
    cfg = make_run_config(kids, family, "supervisor-demo", callbacks=[rec])
    ctx = request_context("일요일은 집에서 쉬고 싶어", start, end, cfg["configurable"]["children"], family)
    result = make_supervisor().invoke({"messages": [HumanMessage(ctx)]}, cfg)
    print("위임 순서:", rec.agents)
    print("호출한 도구:", rec.tools)
    print("composer 결과 앞부분:", last_agent_text(result["messages"], "composer")[:300])
