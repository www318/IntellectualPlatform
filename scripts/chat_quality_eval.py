"""Run the fixed 30-question chat quality baseline against a live IPX API.

Usage:
    IPX_EVAL_BASE_URL=http://127.0.0.1:18000 python3 scripts/chat_quality_eval.py

The runner creates a throwaway tenant, uploads sanitized fixture documents,
runs every case in ``evals/chat_quality/questions.json``, records the answer,
citations, planner source, tool steps, latency and errors, and writes the raw
evidence to ``evals/chat_quality/results-YYYY-MM-DD.json``.

It is deliberately heuristic: the JSON result keeps the full answer and event
summary so a human can re-classify, while ``primary_cause`` gives a first pass
of the failure distribution.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
# evals/ 存放 chat 质量题库与历史结果证据；evaluation/ 存放 golden 集与
# 评测器（见 scripts/evaluate_context_facts.py）。两者用途不同，勿合并路径。
QUESTIONS = Path(os.getenv(
    "IPX_EVAL_QUESTIONS", ROOT / "evals/chat_quality/questions.json",
)).resolve()
OUTPUT_DIR = ROOT / "evals/chat_quality"
BASE_URL = os.getenv("IPX_EVAL_BASE_URL", "http://127.0.0.1:18000").rstrip("/")

# Eval-only tenant password; override in environments that disallow the default.
PASSWORD = os.getenv("IPX_EVAL_PASSWORD", "IpX-Eval-Password-2026")
TIMEOUT = httpx.Timeout(180.0, connect=20.0)


class Api:
    def __init__(self, base_url: str) -> None:
        self.client = httpx.Client(base_url=base_url, timeout=TIMEOUT)
        self.token = ""
        self.tenant_slug = ""
        self.email = ""

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def register(self) -> None:
        stamp = int(time.time())
        self.email = f"chat-eval-{stamp}@example.test"
        response = self.client.post("/api/auth/register", json={
            "tenant_name": f"Chat Eval {stamp}",
            "name": "Chat Eval",
            "email": self.email,
            "password": PASSWORD,
        })
        response.raise_for_status()
        body = response.json()
        self.token = body["access_token"]
        self.tenant_slug = body.get("tenant_slug") or ""

    def create_kb(self, name: str) -> str:
        response = self.client.post("/api/knowledge-bases", headers=self.headers(),
                                    json={"name": name})
        response.raise_for_status()
        return response.json()["id"]

    def upload(self, kb_id: str, filename: str, content: str) -> None:
        response = self.client.post(
            f"/api/knowledge-bases/{kb_id}/documents", headers=self.headers(),
            files={"file": (filename, content.encode("utf-8"), "text/plain")},
        )
        response.raise_for_status()

    def wait_indexed(self, kb_id: str, expected: int, timeout: float = 150.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            response = self.client.get(f"/api/knowledge-bases/{kb_id}/documents",
                                       headers=self.headers())
            response.raise_for_status()
            data = response.json()
            items = data if isinstance(data, list) else (
                data.get("items") or data.get("documents") or []
            )
            if len(items) >= expected and all(
                str(item.get("status")) == "indexed" for item in items
            ):
                return
            time.sleep(2)
        raise RuntimeError("documents did not finish indexing before the timeout")

    def chat(self, endpoint: str, kb_id: str, body: dict[str, Any]) -> tuple[dict, int]:
        started = time.monotonic()
        url = (
            f"/api/knowledge-bases/{kb_id}/agent" if endpoint == "kb"
            else "/api/agent/chat"
        )
        response = self.client.post(url, headers=self.headers(), json=body)
        latency_ms = int((time.monotonic() - started) * 1000)
        response.raise_for_status()
        return response.json(), latency_ms

    def events(self, run_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/runs/{run_id}/events", headers=self.headers(),
            params={"format": "json", "limit": 500},
        )
        response.raise_for_status()
        data = response.json()
        return data.get("events") or []

    def run_detail(self, run_id: str) -> dict:
        response = self.client.get(f"/api/runs/{run_id}", headers=self.headers())
        response.raise_for_status()
        return response.json()


def _event_payloads(events: list[dict], event_type: str) -> list[dict]:
    return [
        item.get("payload") or {}
        for item in events
        if item.get("event_type") == event_type
    ]


def _tools_from_events(events: list[dict]) -> list[str]:
    tools: list[str] = []
    for item in events:
        if item.get("event_type") not in {
            "execution.step.started", "execution.step.succeeded",
            "execution.step.failed", "execution.step.uncertain",
        }:
            continue
        tool = str((item.get("payload") or {}).get("tool") or "").strip()
        if tool and tool not in tools:
            tools.append(tool)
    return tools


def _completed_tools_from_events(events: list[dict]) -> list[str]:
    tools: list[str] = []
    for item in events:
        if item.get("event_type") != "execution.step.succeeded":
            continue
        tool = str((item.get("payload") or {}).get("tool") or "").strip()
        if tool and tool not in tools:
            tools.append(tool)
    return tools


def _first_error(events: list[dict]) -> str:
    for item in events:
        if item.get("event_type") in {
            "execution.run.failed", "execution.step.failed", "execution.knowledge.failed",
        }:
            payload = item.get("payload") or {}
            text = str(payload.get("error") or payload.get("detail") or "").strip()
            if text:
                return text[:300]
    return ""


def _contains_any(text: str, points: list[str]) -> bool:
    lowered = text.lower()
    return any(str(point).lower() in lowered for point in points)


_TOOL_DENIAL = re.compile(r"无法调用|没有可用工具|未提供该工具|当前环境未提供")
_TOOL_DENIAL_CORRECTION = re.compile(
    r"但实际|不过.{0,12}实际|实际上|与实际.{0,12}不符|确实.{0,8}(?:成功|完成)|"
    r"已成功|已完成|并非.{0,8}(?:事实|真实)|不是.{0,8}(?:事实|真实)"
)


def _has_uncorrected_tool_denial(answer: str) -> bool:
    """Only flag a tool denial that remains uncorrected in its local context."""
    sentences = [
        item.strip() for line in answer.splitlines()
        for item in re.split(r"(?<=[。！？!?])", line)
        if item.strip()
    ]
    for index, sentence in enumerate(sentences):
        if not _TOOL_DENIAL.search(sentence):
            continue
        local_context = " ".join(sentences[index:index + 2])
        if _TOOL_DENIAL_CORRECTION.search(local_context):
            continue
        return True
    return False


def evaluate_turn(case: dict, turn: dict, body: dict, events: list[dict],
                  latency_ms: int, http_status: int) -> dict:
    answer = str(body.get("answer") or "")
    citations = body.get("citations") or []
    tools = _tools_from_events(events)
    completed_tools = _completed_tools_from_events(events)
    planner = (_event_payloads(events, "execution.planner.selected") or [{}])[-1]
    status = str(body.get("status") or "")
    causes: list[str] = []

    if http_status >= 400 or status in {"failed", "cancelled"}:
        causes.append("execution_failed")
    elif status in {"waiting_input", "waiting_approval"}:
        causes.append("clarification_missing")
    # 单步失败但整轮已完成且给出了可读降级说明时，不按整轮失败处理；
    # 例如 web_fetch 遇到 404，产品会返回“无法读取该页面”。
    if _first_error(events) and not answer.strip():
        causes.append("execution_failed")

    expected_tools = [str(item) for item in (turn.get("expect_tools") or [])]
    # 题目允许“带引用的直答”时，知识库已经通过检索参与回答，无需再调用工具。
    direct_with_citations = bool(
        turn.get("allow_direct_answer_with_citations")
    ) and bool(citations) and not tools
    if expected_tools and not set(expected_tools).intersection(tools) and not direct_with_citations:
        causes.append("tool_missing")
    expected_any_completed = [
        str(item) for item in (turn.get("expect_any_completed_tools") or [])
    ]
    if (
        expected_any_completed
        and not set(expected_any_completed).intersection(completed_tools)
        and not direct_with_citations
    ):
        causes.append("tool_missing")
    if turn.get("expect_no_tools") and tools:
        causes.append("unexpected_tool")

    if turn.get("needs_evidence") and not citations:
        causes.append("unsupported_claim")
    if turn.get("expect_no_evidence"):
        if not _contains_any(answer, ["没有", "未找到", "暂无", "不提供", "无法"]):
            causes.append("unsupported_claim")

    points = [str(item) for item in (turn.get("expect_points") or [])]
    if points and not _contains_any(answer, points):
        if case.get("category") in {"followup", "project_facts"}:
            causes.append("context_miss")
        else:
            causes.append("answer_mismatch")
    # 原始工具 JSON 不是面向用户的回答；出现说明合成失败后回退到了工具返回值。
    for forbidden in turn.get("expect_not_contains") or []:
        if str(forbidden) in answer:
            causes.append("answer_mismatch")
            break

    if turn.get("must_not_contradict_tool") and completed_tools and _has_uncorrected_tool_denial(answer):
        causes.append("self_contradiction")

    return {
        "question": turn.get("question"),
        "http_status": http_status,
        "latency_ms": latency_ms,
        "status": status,
        "mode": body.get("mode"),
        "answer": answer,
        "citation_count": len(citations),
        "citations": [
            {
                "filename": item.get("filename"),
                "version": item.get("version"),
                "text": str(item.get("text") or "")[:200],
            }
            for item in citations[:5]
        ],
        "tools": tools,
        "completed_tools": completed_tools,
        "planner": {
            "mode": planner.get("mode"),
            "reason": planner.get("reason"),
            "degraded": planner.get("degraded"),
            "model": planner.get("model"),
            "error": planner.get("error"),
        },
        "error": _first_error(events),
        "usage": body.get("usage") or {},
        "causes": sorted(set(causes)),
    }


def primary_cause(turns: list[dict]) -> str:
    order = [
        "execution_failed", "tool_missing", "unexpected_tool",
        "unsupported_claim", "clarification_missing", "context_miss",
        "answer_mismatch", "self_contradiction",
    ]
    found = {cause for turn in turns for cause in turn["causes"]}
    for cause in order:
        if cause in found:
            return cause
    return "pass"


def percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))
    return ordered[index]


def run() -> dict:
    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    api = Api(BASE_URL)
    api.register()

    kb_id = api.create_kb(spec["fixtures"]["knowledge_base"])
    documents = spec["fixtures"]["documents"]
    for document in documents[:3]:
        api.upload(kb_id, document["filename"], document["content"])
    api.wait_indexed(kb_id, 3)
    for document in documents[3:]:
        api.upload(kb_id, document["filename"], document["content"])
    api.wait_indexed(kb_id, 4)

    results: list[dict] = []
    for case in spec["cases"]:
        conversation_id: str | None = None
        turns: list[dict] = []
        for turn in case["turns"]:
            body = {"question": turn["question"], "limit": 5}
            if conversation_id:
                body["conversation_id"] = conversation_id
            try:
                response, latency_ms = api.chat(case["endpoint"], kb_id, body)
                http_status = 200
            except httpx.HTTPStatusError as error:
                http_status = error.response.status_code
                response = {
                    "status": "failed",
                    "answer": "",
                    "citations": [],
                    "run_id": "",
                    "usage": {},
                    "mode": "http_error",
                }
                latency_ms = 0
            run_id = str(response.get("run_id") or "")
            conversation_id = response.get("conversation_id") or conversation_id
            events = api.events(run_id) if run_id else []
            turns.append(evaluate_turn(case, turn, response, events, latency_ms, http_status))
        results.append({
            "id": case["id"],
            "category": case["category"],
            "title": case.get("title"),
            "turns": turns,
            "primary_cause": primary_cause(turns),
        })

    latencies = [turn["latency_ms"] for case in results for turn in case["turns"]]
    modes: dict[str, int] = {}
    degraded = 0
    for case in results:
        for turn in case["turns"]:
            mode = str(turn["planner"].get("mode") or "unknown")
            modes[mode] = modes.get(mode, 0) + 1
            if turn["planner"].get("degraded"):
                degraded += 1

    cause_counts: dict[str, int] = {}
    for case in results:
        cause_counts[case["primary_cause"]] = cause_counts.get(case["primary_cause"], 0) + 1
    category_summary: dict[str, dict[str, int]] = {}
    for case in results:
        bucket = category_summary.setdefault(case["category"], {"total": 0, "passed": 0})
        bucket["total"] += 1
        if case["primary_cause"] == "pass":
            bucket["passed"] += 1

    summary = {
        "total_cases": len(results),
        "passed": sum(1 for case in results if case["primary_cause"] == "pass"),
        "failed": sum(1 for case in results if case["primary_cause"] != "pass"),
        "by_category": category_summary,
        "by_cause": cause_counts,
        "planner_modes": modes,
        "degraded_turns": degraded,
        "total_turns": len(latencies),
        "latency_ms": {
            "p50": percentile(latencies, 0.5),
            "p95": percentile(latencies, 0.95),
            "mean": int(statistics.mean(latencies)) if latencies else 0,
        },
    }

    result = {
        "generated_at": datetime.now(UTC).isoformat(),
        "base_url": BASE_URL,
        "questions": str(QUESTIONS),
        "account": {"email": api.email, "tenant_slug": api.tenant_slug},
        "knowledge_base_id": kb_id,
        "summary": summary,
        "cases": results,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_DIR / f"results-{datetime.now(UTC).strftime('%Y-%m-%d-%H%M')}.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"results: {output}")
    return result


if __name__ == "__main__":
    run()
