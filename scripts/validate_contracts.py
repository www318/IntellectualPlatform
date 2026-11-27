#!/usr/bin/env python3
"""Validate checked-in IPX JSON Schema, OpenAPI YAML, and protobuf source contracts."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    errors: list[str] = []
    try:
        import yaml
        from jsonschema import Draft202012Validator
    except ImportError as exc:
        print(f"Missing validator dependency: {exc}. Install requirements-dev.txt", file=sys.stderr)
        return 2

    schema_files = sorted((ROOT / "contracts/events").glob("*.schema.json"))
    for path in schema_files:
        try:
            schema = json.loads(path.read_text())
            Draft202012Validator.check_schema(schema)
            print(f"VALID JSON Schema  {path.relative_to(ROOT)}")
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")

    api_files = sorted((ROOT / "contracts/openapi").glob("*.yaml"))
    for path in api_files:
        try:
            document = yaml.safe_load(path.read_text())
            if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
                raise ValueError("expected an OpenAPI 3.x document")
            if not isinstance(document.get("paths"), dict) or not document["paths"]:
                raise ValueError("paths must contain at least one operation")
            print(f"VALID OpenAPI       {path.relative_to(ROOT)}")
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
    print(f"\nValidated {len(schema_files)} event schemas, {len(api_files)} OpenAPI files, {len(proto_files)} protobuf files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
