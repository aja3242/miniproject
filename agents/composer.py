# agents/composer.py - 일정 편성 담당: 고정 일과에 활동 후보를 30분 슬롯으로 배치하고 규칙 검사를 통과시킴
from dotenv import load_dotenv
from langchain.agents import create_agent

from common import make_llm
from config import SLOT_MINUTES, ACTIVITY_MIN_MINUTES, ACTIVITY_MAX_MINUTES
from tools import validate_timetable

load_dotenv()

SLOT_SHAPE = (
    '{"period_start": "YYYY-MM-DD", "period_end": "YYYY-MM-DD", "children": ["child_id", ...], '
    '"days": [{"date": "YYYY-MM-DD", "slots": [고정 슬롯 그대로..., '
    '{"slot_id": "d1_s01", "start": "10:00", "end": "11:00", "kind": "activity", "children": [], '
    '"title": "활동명", "indoor": true, "activity_id": "act_015", "place": "집", '
    '"roles": [{"child": "child_id", "role": "역할", "difficulty": "쉬움|보통|어려움"}], '
    '"domains": ["예술경험"], "subjects": [], "sources": [{"doc": "활동 카드", "section": "act_015 활동명"}], '
    '"parent_guide": {"questions": ["...", "..."], "tip": "...", "materials": ["..."]}, '
    '"safety_note": "", "event": null}]}], "notices": ["요청을 그대로 넣지 못한 이유와 대신 넣은 활동 (없으면 빈 목록)"]}'
)

COMPOSER_PROMPT = (
    "너는 일정 편성 담당이다. 고정 일과 슬롯과 코치가 고른 활동 후보, 장소·날씨 보고로 날짜별 시간표 JSON을 만든다.\n"
    "[시간표 규칙]\n"
    f"- 시각은 {SLOT_MINUTES}분 단위, 활동 하나는 {ACTIVITY_MIN_MINUTES}~{ACTIVITY_MAX_MINUTES}분, 하루 시간 범위 안.\n"
    "- 고정 일과 슬롯(식사·낮잠)은 slot_id·시각을 바꾸지 말고 그대로 넣는다. 활동이 그 시간을 침범하면 안 된다.\n"
    "- children이 빈 목록이면 모든 아이가 함께한다. 어린 아이 낮잠 시간에는 큰 아이만(children에 큰 아이 id) 개별 활동을 넣을 수 있다.\n"
    "- 활동 slot_id는 'd{날짜순번}_s{두 자리}' 형식으로 겹치지 않게 붙인다.\n"
    "- 실내 전환 사유가 있는 날은 indoor=true 활동만 넣는다. 하루 활동은 3~4개, 활동 사이에 쉼(kind=rest)을 넣어도 된다.\n"
    "- sources는 코치 후보의 '[출처: 문서 > 섹션]'을 doc='문서', section='섹션'으로 나눠 그대로 옮긴다. 새 출처를 지어내지 않는다.\n"
    "- 웹 검색 행사를 넣을 때는 activity_id를 null로, event에 {\"url\": 링크, \"name\": 장소·날씨 보고의 행사 이름 그대로, "
    "\"permanent\": 상설 장소면 true 아니면 false, \"notice\": \"\"}를 넣는다. 링크가 없으면 넣지 않는다.\n"
    "- 날씨·안전·연령·행사 없음 때문에 부모 요청을 그대로 넣지 못하면 notices에 이유와 대신 넣은 활동을 한 문장으로 적는다 "
    "(예: '이틀 모두 비 예보라 공원 대신 집에서 몸을 쓰는 활동을 넣었습니다').\n"
    "- 과학관·박물관·도서관 같은 외출 장소는 운영 시간을 고려해 10:00 이후에 시작한다.\n"
    "- 날짜가 있는 행사는 보고에 적힌 그 날짜에만 넣는다. 시작·끝 시각이 보고에 있으면 그대로 쓴다. 행사 이름·날짜·시각을 지어내지 않는다.\n"
    "[절차]\n"
    "1. 시간표 JSON을 만든다.\n"
    "2. validate_timetable에 JSON 문자열을 넣어 검사한다. '검사 실패'면 사유를 고쳐 다시 검사한다 (최대 3번).\n"
    "3. 마지막 답에는 검사한 최종 JSON만 ```json 코드 블록 하나로 낸다.\n"
    f"[JSON 모양]\n{SLOT_SHAPE}\n"
    "[규칙]\n"
    "- 활동을 새로 고르거나 날씨를 조사하지 않는다. 후보가 모자라면 그 사실을 JSON 밖 한 줄로 알린다.\n"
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
