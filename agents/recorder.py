# agents/recorder.py - 하위 에이전트 안의 도구 호출·위임 순서·검색된 인용 키 기록 (day7 run_eval.py의 ToolRecorder)
import re

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler

load_dotenv()

CITE_PATTERN = re.compile(r"\[출처: ([^\]]+)\]")
# tools.wrap_search_results()가 만드는 결과 한 건: "- 제목: …\n  링크: …\n  요약: …"
EVENT_PATTERN = re.compile(r"- 제목: (.*?)\n  링크: (https?://\S+)\n  요약: (.*?)(?=\n- 제목: |\n<<<검색결과 끝>>>|\Z)", re.S)


class ToolRecorder(BaseCallbackHandler):
    """하위 Agent 안에서 일어난 도구 호출까지 전부 기록합니다.
    실습 본문에 더해, 검색 결과의 '[출처: 문서 > 섹션]'을 모아 근거 인용 검증(P4-5)에 씁니다."""

    def __init__(self):
        self.tools, self.sources, self.agents = [], [], []
        self.cites: set[str] = set()
        # 링크별 검색 결과 제목·요약: 시간표의 행사 이름·날짜가 실제 검색 내용에 있는지 검사할 때 씁니다
        self.event_texts: dict[str, str] = {}
        # 일정 편성 담당이 validate_timetable에 넣은 배치 JSON (마지막 답에 JSON을 다시 쓰지 않게 여기서 가져옴)
        self.timetables: list[str] = []

    @property
    def event_urls(self) -> set[str]:
        return set(self.event_texts)

    def on_tool_start(self, serialized, input_str, **kwargs):
        name = (serialized or {}).get("name", "")
        if name.startswith("transfer_to_"):
            self.agents.append(name[len("transfer_to_"):])
        elif name and not name.startswith("transfer_back"):
            self.tools.append(name)
        if name == "validate_timetable":
            inputs = kwargs.get("inputs") or {}
            self.timetables.append(inputs.get("schedule_json") or input_str)

    def on_tool_end(self, output, **kwargs):
        text = str(getattr(output, "content", output))
        self.sources.append(text[:300])
        self.cites.update(c.strip() for c in CITE_PATTERN.findall(text))
        for title, url, snippet in EVENT_PATTERN.findall(text):
            # 같은 링크가 여러 검색에 나오면 내용을 이어 붙입니다
            self.event_texts[url] = (self.event_texts.get(url, "") + f"\n{title}\n{snippet}").strip()


if __name__ == "__main__":
    # 교육용 더미 데이터: 도구 결과 문자열에서 인용 키·행사 링크·배치 JSON을 모으는지 확인 (LLM 호출 없음)
    rec = ToolRecorder()
    rec.on_tool_start({"name": "transfer_to_scout"}, "")
    rec.on_tool_start({"name": "retrieve_activities"}, "실내 놀이")
    rec.on_tool_end("[출처: 활동 카드 > act_015 소금 반죽 놀이]\n본문 ...")
    rec.on_tool_end("<<<검색결과 시작>>>\n- 제목: 성남 어린이 체험전 (12/12~12/20)\n  링크: https://example.com/e1\n"
                    "  요약: 교육용 더미 행사 요약\n<<<검색결과 끝>>>")
    rec.on_tool_start({"name": "validate_timetable"}, "", inputs={"schedule_json": '{"days": []}'})
    print("위임:", rec.agents, "/ 도구:", rec.tools)
    print("인용 키:", rec.cites)
    print("행사 링크:", rec.event_urls, "/ 요약:", rec.event_texts)
    print("배치 JSON:", rec.timetables)
