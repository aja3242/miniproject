# agents/recorder.py - 하위 에이전트 안의 도구 호출·위임 순서·검색된 인용 키 기록 (day7 run_eval.py의 ToolRecorder)
import re

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler

load_dotenv()

CITE_PATTERN = re.compile(r"\[출처: ([^\]]+)\]")


class ToolRecorder(BaseCallbackHandler):
    """하위 Agent 안에서 일어난 도구 호출까지 전부 기록합니다.
    실습 본문에 더해, 검색 결과의 '[출처: 문서 > 섹션]'을 모아 근거 인용 검증(P4-5)에 씁니다."""

    def __init__(self):
        self.tools, self.sources, self.agents = [], [], []
        self.cites: set[str] = set()
        self.event_urls: set[str] = set()

    def on_tool_start(self, serialized, input_str, **kwargs):
        name = (serialized or {}).get("name", "")
        if name.startswith("transfer_to_"):
            self.agents.append(name[len("transfer_to_"):])
        elif name and not name.startswith("transfer_back"):
            self.tools.append(name)

    def on_tool_end(self, output, **kwargs):
        text = str(getattr(output, "content", output))
        self.sources.append(text[:300])
        self.cites.update(c.strip() for c in CITE_PATTERN.findall(text))
        self.event_urls.update(re.findall(r"링크: (https?://\S+)", text))
