#!/usr/bin/env python3
"""Read-only route/auth inventory for the IPX Desktop 2.0 baseline.

The generated OpenAPI document intentionally does not declare security
schemes, so it cannot tell a UI auditor which pages are admin-only.  This
script inspects the FastAPI route handlers directly and records the
authentication dependency plus the explicit ``require_admin`` guard.

Usage:
    python3 scripts/audit_desktop_permissions.py
    python3 scripts/audit_desktop_permissions.py --out build/.../api-permissions.json
"""
from __future__ import annotations

import argparse
import ast
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTERS = ROOT / "services" / "api" / "routers"
OPENAPI = ROOT / "contracts" / "openapi" / "ipx-api-v1.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def dep_name(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - defensive only for malformed source
        return "?"


def route_dependencies(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, ast.AST]]:
    """Return (argument, default) for positional and keyword-only parameters."""
    args = list(fn.args.args)
    pairs = list(zip(args[-len(fn.args.defaults):], fn.args.defaults))
    pairs += [(arg, default) for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults) if default is not None]
    return pairs


def depends_in(node: ast.AST) -> list[str]:
    names: list[str] = []
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Name)
            and child.func.id == "Depends"
            and child.args
        ):
            names.append(dep_name(child.args[0]))
    return names


def scan_routes() -> list[dict]:
    rows: list[dict] = []
    for file in sorted(ROUTERS.glob("*.py")):
        source = file.read_text()
        tree = ast.parse(source)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in fn.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr in HTTP_METHODS
                ):
                    continue
                path = (
                    decorator.args[0].value
                    if decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                    else None
                )
                dependencies: list[str] = []
                for _, default in route_dependencies(fn):
                    dependencies.extend(depends_in(default))
                admin_guard = any(
                    isinstance(node, ast.Name) and node.id in {"require_admin", "is_admin"}
                    for node in ast.walk(fn)
                )
                if any("current_user" in d for d in dependencies):
                    auth = "admin" if admin_guard else "user"
                elif any("device_identity" in d for d in dependencies):
                    auth = "device"
                elif any(
                    marker in (ast.get_source_segment(source, fn) or "")
                    for marker in (
                        "internal_auth",
                        "begin_verification",
                        "verify_signed_request",
                        "_signed_context",
                    )
                ):
                    auth = "internal_hmac"
                else:
                    auth = "public"
                rows.append(
                    {
                        "module": f"services/api/routers/{file.name}",
                        "method": decorator.func.attr.upper(),
                        "path": path,
                        "function": fn.name,
                        "dependencies": sorted(set(dependencies)),
                        "auth": auth,
                        "admin_guard": admin_guard,
                    }
                )
                break
    return sorted(rows, key=lambda r: (r["path"] or "", r["method"], r["function"]))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out",
        default="build/desktop/qa/desktop-2.0/p0/api-permissions.json",
    )
    args = parser.parse_args()
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out

    rows = scan_routes()
    by_module: dict[str, dict] = {}
    for row in rows:
        mod = by_module.setdefault(
            row["module"],
            {"routes": 0, "user": 0, "admin": 0, "device": 0, "internal_hmac": 0, "public": 0},
        )
        mod["routes"] += 1
        mod[row["auth"]] += 1

    openapi_ops: list[tuple[str, str]] = []
    if OPENAPI.exists():
        spec = json.loads(OPENAPI.read_text())
        for path, methods in spec.get("paths", {}).items():
            for method in methods:
                if method.lower() in HTTP_METHODS:
                    openapi_ops.append((path, method.upper()))

    # Route decorators live below the application's /api prefix for many
    # modules.  Keep this comparison descriptive; it is not an assertion
    # that every handler must be represented in the checked-in OpenAPI file.
    route_keys = {(r["path"], r["method"]) for r in rows}
    spec_keys = set(openapi_ops)
    summary = {
        "routeHandlers": len(rows),
        "auth": dict(collections.Counter(r["auth"] for r in rows)),
        "adminGuardHandlers": sum(1 for r in rows if r["admin_guard"]),
        "openapiOperations": len(openapi_ops),
        "routeHandlersNotMatchedInOpenApi": len(route_keys - spec_keys),
        "openapiOperationsNotMatchedByHandlerPath": len(spec_keys - route_keys),
    }
    payload = {
        "schema": "ipx-desktop-2.0-api-permissions-v1",
        "method": "Python AST of services/api/routers/*.py; static classification only",
        "summary": summary,
        "byModule": by_module,
        "publicHandlers": [r for r in rows if r["auth"] == "public"],
        "deviceHandlers": [r for r in rows if r["auth"] == "device"],
        "internalHmacHandlers": [r for r in rows if r["auth"] == "internal_hmac"],
        "adminGuardHandlers": [r for r in rows if r["admin_guard"]],
        "handlers": rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"wrote": str(out.relative_to(ROOT)), **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
