# eval/local_tracer.py - 실행 기록을 JSONL 파일로 남기는 콜백 핸들러 (day7 local_tracer.py 차용)
"""실습 FileTracer를 그대로 가져오고, get_text는 공통 모듈(common.py)에서 import 합니다 (CLAUDE.md 규칙 2).
실습과 다른 점: 문항 id를 기록마다 붙여 평가 50문항의 기록을 한 파일에서 나눠 볼 수 있게 했습니다."""
import json
import time
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler

from common import get_text

load_dotenv()


class FileTracer(BaseCallbackHandler):
    """LLM 호출, 도구 호출을 JSONL 한 줄씩 기록한다."""

    def __init__(self, path: str = "trace.jsonl", case_id: str = ""):
        self.path = Path(path)
        self.case_id = case_id
        self._starts = {}   # run_id -> 시작 시각

    def _write(self, record: dict):
        record["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if self.case_id:
            record["case"] = self.case_id
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---- LLM ----
    def on_chat_model_start(self, serialized, messages, *, run_id, **kw):
        self._starts[run_id] = time.time()
        flat = [get_text(m)[:200] for batch in messages for m in batch]
        self._write({"event": "llm_start", "run_id": str(run_id), "input": flat})

    def on_llm_end(self, response, *, run_id, **kw):
        elapsed = time.time() - self._starts.pop(run_id, time.time())
        usage = {}
        gen = response.generations[0][0]
        msg = getattr(gen, "message", None)
        if msg is not None and getattr(msg, "usage_metadata", None):
            usage = msg.usage_metadata     # 입력, 출력 토큰 수
        self._write({
            "event": "llm_end", "run_id": str(run_id),
            "output": gen.text[:200], "latency_s": round(elapsed, 2),
            "usage": usage,
        })

    # ---- 도구 ----
    def on_tool_start(self, serialized, input_str, *, run_id, **kw):
        self._starts[run_id] = time.time()
        self._write({"event": "tool_start", "run_id": str(run_id),
                     "tool": (serialized or {}).get("name"), "input": str(input_str)[:200]})

    def on_tool_end(self, output, *, run_id, **kw):
        elapsed = time.time() - self._starts.pop(run_id, time.time())
        self._write({"event": "tool_end", "run_id": str(run_id),
                     "output": str(output)[:200], "latency_s": round(elapsed, 2)})

    def on_llm_error(self, error, *, run_id, **kw):
        self._write({"event": "llm_error", "run_id": str(run_id), "error": str(error)})


if __name__ == "__main__":
    # 교육용 더미 데이터: 가짜 도구 호출 한 번을 기록하고 JSONL을 읽어 확인 (LLM 호출 없음, 임시 파일은 지움)
    import tempfile
    from uuid import uuid4
    path = Path(tempfile.gettempdir()) / "trace_demo.jsonl"
    tracer = FileTracer(str(path), case_id="q00")
    rid = uuid4()
    tracer.on_tool_start({"name": "get_weather"}, "2026-12-12", run_id=rid)
    tracer.on_tool_end("맑음, 2~8°C", run_id=rid)
    for line in path.read_text(encoding="utf-8").splitlines():
        print(line)
    path.unlink()
