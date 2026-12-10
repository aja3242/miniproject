# agents/composer.py - 일정 편성 담당: 활동 후보를 30분 슬롯에 배치하는 짧은 JSON을 만들고 규칙 검사를 통과시킴
from dotenv import load_dotenv
from langchain.agents import create_agent

from common import make_llm
from config import SLOT_MINUTES, ACTIVITY_MIN_MINUTES, ACTIVITY_MAX_MINUTES
from tools import validate_timetable

load_dotenv()

SLOT_SHAPE = (
    '{"days": [{"date": "YYYY-MM-DD", "slots": ['
    '{"start": "10:00", "end": "11:00", "activity_id": "act_015", "children": [], '
    '"roles": [{"child": "child_id", "role": "역할", "difficulty": "쉬움|보통|어려움"}], '
    '"extra_question": "아이 관심사에 맞춘 부모 질문 1개 (선택)"}, '
    '{"start": "13:30", "end": "14:30", "activity_id": "act_033", "children": ["큰 아이 id"]}, '
    '{"start": "15:00", "end": "15:30", "kind": "rest"}, '
    '{"start": "10:00", "end": "12:00", "title": "행사 이름", "indoor": true, "place": "장소", '
    '"event": {"url": "링크", "name": "행사 이름", "permanent": false}, '
    '"domains": ["사회관계"], "questions": ["질문1", "질문2"], "tip": "부모 팁"}]}], '
    '"notices": ["요청을 그대로 넣지 못한 이유와 대신 넣은 활동 (없으면 빈 목록)"]}'
)

COMPOSER_PROMPT = (
    "너는 일정 편성 담당이다. 고정 일과 슬롯과 코치가 고른 활동 후보, 장소·날씨 보고로 날짜별 활동 배치 JSON을 만든다.\n"
    "[짧은 형식] 활동마다 시각·activity_id·참여 아이·형제 역할·관심사 맞춤 질문 1개만 적는다. "
    "제목·장소·발달 영역·출처·부모 질문·팁·준비물과 식사·낮잠 슬롯, slot_id는 프로그램이 활동 카드에서 채우므로 적지 않는다.\n"
    "[시간표 규칙]\n"
    f"- 시각은 {SLOT_MINUTES}분 단위, 활동 하나는 {ACTIVITY_MIN_MINUTES}~{ACTIVITY_MAX_MINUTES}분, 하루 시간 범위 안.\n"
    "- 고정 일과 슬롯(식사·낮잠) 시간을 활동이 침범하면 안 된다 (고정 슬롯 자체는 적지 않는다).\n"
    "- children이 빈 목록이면 모든 아이가 함께한다. 어린 아이 낮잠 시간에는 큰 아이만(children에 큰 아이 id) 개별 활동을 넣을 수 있다.\n"
    "- roles는 아이 두 명 이상이 함께하는 활동에만 적는다.\n"
    "- activity_id는 코치 후보에 있는 것만 쓴다. 실내 전환 사유가 있는 날은 실내 활동 후보만 넣는다. "
    "하루 활동은 3~4개, 활동 사이에 쉼(kind=rest)을 넣어도 된다.\n"
    "- 웹 검색 행사는 activity_id 없이 title·indoor·place와 event{url, name: 장소·날씨 보고의 행사 이름 그대로, "
    "permanent: 상설 장소면 true}를 적는다. 활동 카드가 없으므로 domains 1~3개·questions 2개·tip도 적는다. "
    "링크가 없으면 넣지 않는다.\n"
    "- 날씨·안전·연령·행사 없음 때문에 부모 요청을 그대로 넣지 못하면 notices에 이유와 대신 넣은 활동을 한 문장으로 적는다 "
    "(예: '이틀 모두 비 예보라 공원 대신 집에서 몸을 쓰는 활동을 넣었습니다').\n"
    "- 과학관·박물관·도서관 같은 외출 장소는 운영 시간을 고려해 10:00 이후에 시작한다.\n"
    "- 날짜가 있는 행사는 보고에 적힌 그 날짜에만 넣는다. 시작·끝 시각이 보고에 있으면 그대로 쓴다. 행사 이름·날짜·시각을 지어내지 않는다.\n"
    "[절차 - 시간표 만들기]\n"
    "1. 배치 JSON을 만들어 바로 validate_timetable에 JSON 문자열로 넣어 검사한다. "
    "'검사 실패'면 사유를 고쳐 다시 검사한다 (최대 3번).\n"
    "2. 마지막 답에는 '검사 통과' 또는 남은 문제 한 줄만 쓴다. 프로그램이 마지막으로 검사한 JSON을 가져가므로 JSON을 다시 적지 않는다.\n"
    "[절차 - 수정 변경안] 수정 요청을 받으면 요청에 적힌 변경안 형식의 JSON을 마지막 답에 그대로 쓴다. "
    "변경 후 슬롯도 위 짧은 형식으로 적는다.\n"
    f"[JSON 모양]\n{SLOT_SHAPE}\n"
    "[규칙]\n"
    "- 활동을 새로 고르거나 날씨를 조사하지 않는다. 후보가 모자라면 그 사실을 한 줄로 알린다.\n"
    "- 담당 범위 밖 요청에는 '담당 범위가 아닙니다'라고 답한다."
)


def make_composer(llm=None):
    return create_agent(llm or make_llm(), [validate_timetable], system_prompt=COMPOSER_PROMPT, name="composer")


if __name__ == "__main__":
    from datetime import date, timedelta
    from langchain_core.messages import HumanMessage
    from agents.context import make_run_config, request_context
    from agents.recorder import ToolRecorder
    from common import get_text

    # 교육용 더미 데이터: 3세 아이 하루, 코치 후보는 활동 카드에서 직접 적어 넣음
    kids = [{"id": "child_demo3", "name": "김하늘", "birth_ym": "2023-05", "interests": ["공룡"],
             "goal_domains": ["의사소통"], "routine": None}]
    family = {"region": "성남시 분당구", "transport": "자가용", "max_travel_min": 40}
    sat = (date.today() + timedelta(days=(5 - date.today().weekday()) % 7)).isoformat()
    rec = ToolRecorder()
    cfg = make_run_config(kids, family, "composer-demo", callbacks=[rec])
    ctx = request_context("", sat, sat, cfg["configurable"]["children"], family)
    candidates = (
        "[코치 후보]\n"
        "- act_041 | 실내 요가와 스트레칭 놀이 | 실내 | 30분 | 모두 | 신체운동·건강, 기본생활 | "
        "[출처: 활동 카드 > act_041 실내 요가와 스트레칭 놀이] | 질문: 나무 자세로 몇 초?, 어디가 늘어나? | 팁: 저녁에 좋음 | 매트\n"
        "- act_040 | 집안일 돕기 미션 | 실내 | 30분 | 모두 | 기본생활, 사회관계 | "
        "[출처: 활동 카드 > act_040 집안일 돕기 미션] | 질문: 어떤 미션이 제일 쉬웠어?, 다음엔 뭘 해볼까? | 팁: 칭찬 구체적으로 | 바구니\n"
        "[장소·날씨 보고] 실내 전환(미세먼지 나쁨)."
    )
    result = make_composer().invoke({"messages": [HumanMessage(ctx + "\n\n" + candidates + "\n시간표를 만들어라.")]}, cfg)
    print(get_text(result["messages"][-1])[:1800])
    print("\n호출한 도구:", rec.tools)
