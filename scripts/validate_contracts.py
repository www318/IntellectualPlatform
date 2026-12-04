#!/usr/bin/env python3
"""Validate checked-in IPX contracts and compare them with the implementation.

Two kinds of check run here:

* the contract files themselves (JSON Schema, OpenAPI 3.1, protobuf), and
* the Java identity controllers against ``contracts/openapi/identity-v1.yaml``
  so a route, path parameter or request-body requirement cannot drift away from
  the published contract without failing CI.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JAVA_IDENTITY = ROOT / "services/identity-java/src/main/java/com/ipx/identity"

_MAPPING = {
    "Get": "get",
    "Post": "post",
    "Put": "put",
    "Delete": "delete",
    "Patch": "patch",
}
_STATUS = re.compile(r"@ResponseStatus\(\s*HttpStatus\.([A-Z_]+)\s*\)")
_STATUS_CODES = {
    "OK": "200", "CREATED": "201", "ACCEPTED": "202", "NO_CONTENT": "204",
    "BAD_REQUEST": "400", "UNAUTHORIZED": "401", "FORBIDDEN": "403",
    "NOT_FOUND": "404", "CONFLICT": "409", "UNPROCESSABLE_ENTITY": "422",
}
#: Presence validators: a field carrying one of these is documented as required.
#: @Email/@Pattern are included because the API rejects a missing value for
#: them in practice (Spring leaves them unchecked on null).
_VALIDATED = {"NotBlank", "NotNull", "NotEmpty", "Email", "Pattern", "Positive", "PositiveOrZero"}
_PRIMITIVES = {"long", "int", "boolean", "double", "float", "short", "byte", "char"}

#: Simple record names that exist in more than one Java package.
_COLLIDING_SCHEMAS = {
    "OrganizationMemberRequest": ("organization", "MemberRequest"),
    "KnowledgeMemberRequest": ("knowledge", "MemberRequest"),
}


class Operation:
    """One Spring handler method.

    A plain class (not a dataclass) keeps the module importable through
    ``importlib`` without registering it in ``sys.modules`` first.
    """

    __slots__ = ("method", "path", "handler", "path_params", "body_type", "body_optional", "success_status")

    def __init__(self, method, path, handler, path_params=None, body_type=None,
                 body_optional=False, success_status="200"):
        self.method = method
        self.path = path
        self.handler = handler
        self.path_params = path_params or set()
        self.body_type = body_type
        self.body_optional = body_optional
        self.success_status = success_status


class Record:
    """One Java record plus the components the API requires."""

    __slots__ = ("package", "name", "required", "all_fields")

    def __init__(self, package, name, required, all_fields):
        self.package = package
        self.name = name
        self.required = required
        self.all_fields = all_fields


def _strip_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"//[^\n]*", "", source)


def _balanced(text: str, start: int) -> tuple[str, int]:
    """Return the content of the parenthesised group starting at ``start``."""
    depth, quote = 0, None
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if char == quote and text[index - 1] != "\\":
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index
    return "", len(text)


def _split_top_level(source: str) -> list[str]:
    parts, depth, quote, start = [], 0, None, 0
    for index, char in enumerate(source):
        if quote:
            if char == quote and source[index - 1] != "\\":
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
        elif char in "([{<":
            depth += 1
        elif char in ")]}>":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(source[start:index].strip())
            start = index + 1
    tail = source[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def parse_records() -> dict[tuple[str, str], Record]:
    """Index every ``public record`` in the identity service."""
    records: dict[tuple[str, str], Record] = {}
    for path in JAVA_IDENTITY.rglob("*.java"):
        source = _strip_comments(path.read_text(encoding="utf-8"))
        package = re.search(r"^package\s+([\w.]+)\s*;", source, re.M)
        package_name = package.group(1).split(".")[-1] if package else ""
        for match in re.finditer(r"public record\s+(\w+)\s*\(", source):
            inside, _ = _balanced(source, match.end() - 1)
            required: set[str] = set()
            all_fields: set[str] = set()
            for component in _split_top_level(inside):
                cleaned = re.sub(r"@\w+(\([^()]*\))?", " ", component).strip()
                tokens = cleaned.split()
                if len(tokens) < 2:
                    continue
                field_name = tokens[-1]
                field_type = " ".join(tokens[:-1])
                all_fields.add(field_name)
                annotations = set(re.findall(r"@(\w+)", component))
                size = re.search(r"@Size\([^)]*min\s*=\s*([1-9]\d*)", component)
                if annotations & _VALIDATED or size or field_type in _PRIMITIVES:
                    required.add(field_name)
            records[(package_name, match.group(1))] = Record(package_name, match.group(1), required, all_fields)
    return records


def parse_controllers() -> list[Operation]:
    """Extract method, path, path parameters and body type from Spring controllers."""
    operations: list[Operation] = []
    for path in sorted(JAVA_IDENTITY.rglob("*Controller.java")):
        source = _strip_comments(path.read_text(encoding="utf-8"))
        prefix = ""
        class_match = re.search(r"@RequestMapping\([^)]*\)\s*(?:@[^\n]*\s*)*public class", source)
        if class_match:
            prefix = re.search(r'"([^"]*)"', class_match.group(0))
            prefix = prefix.group(1) if prefix else ""
        found = list(re.finditer(r"@(Get|Post|Put|Delete|Patch)Mapping\s*(\([^)]*\))?", source))
        for index, match in enumerate(found):
            chunk_end = found[index + 1].start() if index + 1 < len(found) else len(source)
            chunk = source[match.end():chunk_end]
            handler = re.search(r"public\s+[\w<>,.\[\]\s]+?\s+(\w+)\s*\(", chunk)
            if not handler:
                continue
            signature, _ = _balanced(chunk, chunk.index("(", handler.start()))
            mapped_path = ""
            if match.group(2):
                quoted = re.search(r'"([^"]*)"', match.group(2))
                mapped_path = quoted.group(1) if quoted else ""
            path_params = set(re.findall(r"@PathVariable(?:\s*\([^)]*\))?\s+[\w<>,.]+\s+(\w+)", signature))
            body = re.search(r"@RequestBody(?:\s*\(([^)]*)\))?\s+([\w<>,.\[\]]+)\s+\w+", signature)
            status = re.search(r"HttpStatus\.([A-Z_]+)", chunk)
            operations.append(Operation(
                method=_MAPPING[match.group(1)],
                path=f"{prefix}{mapped_path}".rstrip("/") or "/",
                handler=handler.group(1),
                path_params=path_params,
                body_type=body.group(2).split(".")[-1] if body else None,
                body_optional="required=false" in (body.group(1) or "") if body else False,
                success_status=_STATUS_CODES.get(status.group(1), "200") if status else "200",
            ))
    return operations


def _resolve_parameter(spec: dict, document: dict) -> dict:
    reference = spec.get("$ref", "")
    if not reference.startswith("#/components/parameters/"):
        return spec
    name = reference.rsplit("/", 1)[-1]
    return document.get("components", {}).get("parameters", {}).get(name, {})


def _schema_name(schema: dict) -> str | None:
    reference = (schema or {}).get("$ref", "")
    return reference.rsplit("/", 1)[-1] if reference else None


def compare_java_to_openapi(path: Path, document: dict) -> list[str]:
    """Every controller route must match the contract, field for field."""
    problems: list[str] = []
    records = parse_records()
    operations = parse_controllers()
    if not operations:
        return [f"{path.name}: no controller operations were parsed"]

    contract: dict[tuple[str, str], dict] = {}
    for route, item in (document.get("paths") or {}).items():
        for method, spec in item.items():
            if method.lower() in {"get", "post", "put", "delete", "patch"}:
                contract[(method.lower(), route)] = spec or {}

    implemented = {(operation.method, operation.path): operation for operation in operations}
    for key in sorted(set(implemented) - set(contract)):
        operation = implemented[key]
        problems.append(
            f"{path.name}: {key[0].upper()} {key[1]} implemented by {operation.handler}() is missing from the contract"
        )
    for key in sorted(set(contract) - set(implemented)):
        problems.append(f"{path.name}: contract declares {key[0].upper()} {key[1]} but no controller implements it")

    for key, operation in sorted(implemented.items()):
        spec = contract.get(key)
        if spec is None:
            continue
        label = f"{key[0].upper()} {key[1]}"

        declared = {
            parameter.get("name")
            for parameter in (_resolve_parameter(item, document) for item in spec.get("parameters", []))
            if parameter.get("in") == "path"
        }
        if declared != operation.path_params:
            problems.append(
                f"{path.name}: {label} path parameters differ — contract {sorted(declared)}, "
                f"implementation {sorted(operation.path_params)}"
            )

        responses = {str(code) for code in (spec.get("responses") or {})}
        if operation.success_status not in responses:
            problems.append(
                f"{path.name}: {label} returns {operation.success_status} but the contract "
                f"documents {sorted(responses)}"
            )

        request = spec.get("requestBody")
        if operation.body_type:
            if request is None:
                problems.append(f"{path.name}: {label} accepts a {operation.body_type} body that the contract omits")
                continue
            if bool(request.get("required", False)) == operation.body_optional:
                problems.append(
                    f"{path.name}: {label} body is "
                    f"{'optional' if operation.body_optional else 'required'} in Java but "
                    f"{'required' if request.get('required') else 'optional'} in the contract"
                )
            schema = (
                request.get("content", {}).get("application/json", {}).get("schema", {})
            )
            schema_name = _schema_name(schema)
            if not schema_name:
                continue
            if schema_name in _COLLIDING_SCHEMAS:
                package, simple = _COLLIDING_SCHEMAS[schema_name]
                record = records.get((package, simple))
            else:
                record = next(
                    (value for (package, simple), value in records.items() if simple == operation.body_type),
                    None,
                )
            if record is None:
                problems.append(
                    f"{path.name}: {label} body type {operation.body_type} has no matching Java record"
                )
                continue
            component = (document.get("components", {}).get("schemas", {}) or {}).get(schema_name, {})
            documented = set(component.get("required") or schema.get("required") or [])
            if documented != record.required:
                problems.append(
                    f"{path.name}: {label} required fields differ for {schema_name} — "
                    f"contract {sorted(documented)}, Java {sorted(record.required)}"
                )
            unknown = documented - record.all_fields
            if unknown:
                problems.append(
                    f"{path.name}: {label} contract requires fields that {operation.body_type} does not declare: {sorted(unknown)}"
                )
        elif request is not None and request.get("required"):
            problems.append(f"{path.name}: {label} contract requires a body the controller never reads")

    return problems


def main() -> int:
    errors: list[str] = []
    try:
        import yaml
        from jsonschema import Draft202012Validator
    except ImportError as exc:
        print(f"Missing validator dependency: {exc}. Install requirements-dev.txt", file=sys.stderr)
        return 2

    schema_files = sorted(
        list((ROOT / "contracts/events").glob("*.schema.json"))
        + list((ROOT / "contracts/json-schema").glob("*.json"))
    )
    for path in schema_files:
        try:
            schema = json.loads(path.read_text())
            Draft202012Validator.check_schema(schema)
            print(f"VALID JSON Schema  {path.relative_to(ROOT)}")
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")

    api_files = sorted(
        list((ROOT / "contracts/openapi").glob("*.yaml"))
        + list((ROOT / "contracts/openapi").glob("*.json"))
    )
    for path in api_files:
        try:
            document = (
                json.loads(path.read_text())
                if path.suffix == ".json"
                else yaml.safe_load(path.read_text())
            )
            if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
                raise ValueError("expected an OpenAPI 3.x document")
            if not isinstance(document.get("paths"), dict) or not document["paths"]:
                raise ValueError("paths must contain at least one operation")
            if path.suffix == ".json":
                # FastAPI 导出的 JSON 快照只校验结构；与运行代码的一致性由
                # scripts/export_openapi.py --check 在 CI 中单独校验。
                print(f"VALID OpenAPI JSON  {path.relative_to(ROOT)} ({len(document['paths'])} paths)")
                continue
            problems = compare_java_to_openapi(path, document)
            if problems:
                errors.extend(f"{path.relative_to(ROOT)}: {problem}" for problem in problems)
            else:
                print(
                    f"VALID OpenAPI       {path.relative_to(ROOT)} "
                    f"({len(parse_controllers())} controller operations match)"
                )
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")

    asyncapi_files = sorted((ROOT / "contracts/asyncapi").glob("*.yaml"))
    for path in asyncapi_files:
        try:
            document = yaml.safe_load(path.read_text())
            if not isinstance(document, dict) or not str(document.get("asyncapi", "")).startswith(("2.", "3.")):
                raise ValueError("expected an AsyncAPI 2.x/3.x document")
            if not isinstance(document.get("channels"), dict) or not document["channels"]:
                raise ValueError("channels must contain at least one channel")
            print(f"VALID AsyncAPI      {path.relative_to(ROOT)} ({len(document['channels'])} channels)")
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")

    proto_files = sorted((ROOT / "proto").rglob("*.proto"))
    for path in proto_files:
        source = path.read_text()
        if not re.search(r"^syntax\s*=\s*\"proto3\"\s*;", source, re.M):
            errors.append(f"{path.relative_to(ROOT)}: proto3 syntax declaration missing")
        elif not re.search(r"^package\s+[\w.]+\s*;", source, re.M):
            errors.append(f"{path.relative_to(ROOT)}: package declaration missing")
        else:
            print(f"VALID protobuf     {path.relative_to(ROOT)}")

    if errors:
        print("\nContract validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(
        f"\nValidated {len(schema_files)} JSON schemas, {len(api_files)} OpenAPI files, "
        f"{len(asyncapi_files)} AsyncAPI files, {len(proto_files)} protobuf files."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
