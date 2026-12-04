"""Reviewer 响应解析（B3-03-03）：JSON → Schema → 领域引用，三层校验。

- 第一层 JSON 合法性：`json.loads`，容忍 ```json 围栏包裹；
- 第二层 Schema 合法性：由 `output_schema.json` 驱动的最小校验器
  （jsonschema 仅在 dev 依赖，生产路径不引入新运行时依赖；校验器直接
  读 Schema 文件，防两者漂移）；
- 第三层 领域合法性：fingerprint 必须一致、finding_id/evidence_id/
  conflict_group_id 必须存在于上下文。第三层只验证**引用合法**，
  证据是否足以支撑结论属于 B3-05。

非法输出处理见 exceptions.py 的矩阵；v1 不做自动修复。
"""
from __future__ import annotations

import json
import re
from typing import Any

from services.change_review.reviewer.exceptions import (
    FingerprintMismatchError,
    ResponseParseError,
    ResponseReferenceError,
    ResponseSchemaError,
)
from services.change_review.reviewer.llm_models import (
    REVIEWER_OUTPUT_SCHEMA_VERSION,
    ReviewerFindingDecision,
    ReviewerInput,
    ReviewerOutput,
)
from services.change_review.reviewer.prompt_builder import load_output_schema

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def parse_reviewer_response(
    raw_response: str,
    *,
    reviewer_input: ReviewerInput,
) -> ReviewerOutput:
    payload = _extract_json(raw_response)
    _validate_schema(payload, load_output_schema(), path="$")
    output = _to_output(payload)
    _validate_fingerprint(output, reviewer_input.context_fingerprint)
    _validate_references(output, reviewer_input)
    return output


def _extract_json(raw_response: str) -> dict[str, Any]:
    text = (raw_response or "").strip()
    if not text:
        raise ResponseParseError("模型响应为空")
    candidates = [text]
    fence = _FENCE_RE.search(text)
    if fence:
        candidates.append(fence.group(1))
    # 兜底：截取首个 { 到最后一个 } 的片段（模型偶尔带前后说明文字）。
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise ResponseParseError("模型响应不是合法 JSON 对象")


# --- 第二层：Schema 校验（最小实现，由 output_schema.json 驱动） ---------------


def _validate_schema(value: Any, schema: dict[str, Any], *, path: str) -> None:
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise ResponseSchemaError(f"{path} 应为 object")
        for name in schema.get("required") or []:
            if name not in value:
                raise ResponseSchemaError(f"{path} 缺少必填字段 {name}")
        properties = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            unknown = set(value) - set(properties)
            if unknown:
                raise ResponseSchemaError(f"{path} 含未知字段 {sorted(unknown)}")
        for name, sub in properties.items():
            if name in value:
                _validate_schema(value[name], sub, path=f"{path}.{name}")
    elif expected == "array":
        if not isinstance(value, list):
            raise ResponseSchemaError(f"{path} 应为 array")
        min_items, max_items = schema.get("minItems"), schema.get("maxItems")
        if min_items is not None and len(value) < min_items:
            raise ResponseSchemaError(f"{path} 少于 {min_items} 项")
        if max_items is not None and len(value) > max_items:
            raise ResponseSchemaError(f"{path} 超过 {max_items} 项")
        item_schema = schema.get("items") or {}
        for index, item in enumerate(value):
            _validate_schema(item, item_schema, path=f"{path}[{index}]")
    elif expected == "string":
        if not isinstance(value, str):
            raise ResponseSchemaError(f"{path} 应为 string")
        min_len, max_len = schema.get("minLength"), schema.get("maxLength")
        if min_len is not None and len(value) < min_len:
            raise ResponseSchemaError(f"{path} 长度不足")
        if max_len is not None and len(value) > max_len:
            raise ResponseSchemaError(f"{path} 长度超过 {max_len}")
        pattern = schema.get("pattern")
        if pattern and not re.search(pattern, value):
            raise ResponseSchemaError(f"{path} 格式不匹配 {pattern}")
        enum = schema.get("enum")
        if enum is not None and value not in enum:
            raise ResponseSchemaError(f"{path} 不在枚举 {enum} 内")
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ResponseSchemaError(f"{path} 应为 number")
        minimum, maximum = schema.get("minimum"), schema.get("maximum")
        if minimum is not None and value < minimum:
            raise ResponseSchemaError(f"{path} 小于 {minimum}")
        if maximum is not None and value > maximum:
            raise ResponseSchemaError(f"{path} 大于 {maximum}")
    elif "enum" in schema and value not in schema["enum"]:
        raise ResponseSchemaError(f"{path} 不在枚举内")


def _to_output(payload: dict[str, Any]) -> ReviewerOutput:
    decisions = [
        ReviewerFindingDecision(
            finding_id=str(item["finding_id"]),
            verdict=str(item["verdict"]),
            confidence=float(item["confidence"]),
            rationale=str(item["rationale"]),
            evidence_ids=[str(v) for v in item.get("evidence_ids") or []],
            conflict_group_ids=[str(v) for v in item.get("conflict_group_ids") or []],
            missing_evidence=[str(v) for v in item.get("missing_evidence") or []],
        )
        for item in payload["decisions"]
    ]
    return ReviewerOutput(
        schema_version=str(payload["schema_version"]),
        context_fingerprint=str(payload["context_fingerprint"]),
        overall_assessment=str(payload["overall_assessment"]),
        decisions=decisions,
        unresolved_questions=[str(v) for v in payload.get("unresolved_questions") or []],
        summary=str(payload["summary"]),
    )


# --- 第三层：领域引用校验 -----------------------------------------------------


def _validate_fingerprint(output: ReviewerOutput, expected: str) -> None:
    if output.context_fingerprint != expected:
        raise FingerprintMismatchError(
            f"输出指纹 {output.context_fingerprint[:16]}… 与执行输入 "
            f"{expected[:16]}… 不一致"
        )
    if output.schema_version != REVIEWER_OUTPUT_SCHEMA_VERSION:
        raise ResponseSchemaError(f"不支持的 schema_version：{output.schema_version}")


def _validate_references(output: ReviewerOutput, reviewer_input: ReviewerInput) -> None:
    known_findings = reviewer_input.finding_ids()
    known_evidence = reviewer_input.evidence_ids()
    known_conflicts = reviewer_input.conflict_group_ids()
    seen: set[str] = set()
    for decision in output.decisions:
        if not decision.finding_id:
            raise ResponseReferenceError("decision.finding_id 为空")
        if decision.finding_id not in known_findings:
            raise ResponseReferenceError(f"不存在的 Finding ID：{decision.finding_id}")
        if decision.finding_id in seen:
            raise ResponseReferenceError(f"Finding 被重复裁决：{decision.finding_id}")
        seen.add(decision.finding_id)
        for evidence_id in decision.evidence_ids:
            if evidence_id not in known_evidence:
                raise ResponseReferenceError(f"不存在的 Evidence ID：{evidence_id}")
        for group_id in decision.conflict_group_ids:
            if group_id not in known_conflicts:
                raise ResponseReferenceError(f"不存在的 Conflict Group ID：{group_id}")
    missing = known_findings - seen
    if missing:
        raise ResponseReferenceError(
            f"未覆盖全部 Finding，缺少 {len(missing)} 条：{sorted(missing)[:5]}"
        )
