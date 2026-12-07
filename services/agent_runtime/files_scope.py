"""Server-owned file authorization for device-side Agent tools.

Patterns are relative POSIX paths. A plain directory path includes its
descendants; ``*`` matches within one path component and ``**`` crosses
components. Invalid policy is rejected when saved and fails closed at runtime.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


class FilesScopeError(ValueError):
    pass


@dataclass(frozen=True)
class ScopeDecision:
    allowed: bool
    normalized_path: str
    reason: str | None = None


def normalize_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise FilesScopeError("path is empty or invalid")
    value = value.replace("\\", "/")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise FilesScopeError("path must be relative")
    parts = [part for part in value.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise FilesScopeError("path traversal is not allowed")
    if not parts:
        return "."
    return "/".join(parts)


def normalize_pattern(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FilesScopeError("scope patterns must be non-empty strings")
    pattern = value.strip().replace("\\", "/")
    if len(pattern) > 512:
        raise FilesScopeError("scope pattern is too long")
    if pattern.startswith("/") or re.match(r"^[A-Za-z]:", pattern):
        raise FilesScopeError("scope patterns must be relative")
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise FilesScopeError("scope patterns must not contain '..'")
    if any("\x00" in part for part in parts):
        raise FilesScopeError("scope patterns contain invalid characters")
    return "/".join(parts)


def _glob_regex(pattern: str) -> re.Pattern[str]:
    out = ["^"]
    i = 0
    while i < len(pattern):
        if pattern[i:i + 2] == "**":
            if i + 2 < len(pattern) and pattern[i + 2] == "/":
                out.append("(?:.*/)?")
                i += 3
                continue
            out.append(".*")
            i += 2
            continue
        if pattern[i] == "*":
            out.append("[^/]*")
        elif pattern[i] == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(pattern[i]))
        i += 1
    out.append("$")
    return re.compile("".join(out))


def _matches(path: str, pattern: str) -> bool:
    if _glob_regex(pattern).fullmatch(path):
        return True
    if pattern.endswith("/**") and path == pattern[:-3]:
        return True
    # A literal directory grant recursively covers files beneath it.
    if not any(char in pattern for char in "*?"):
        return path.startswith(pattern.rstrip("/") + "/")
    return False


def normalize_scope(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as error:
            raise FilesScopeError("files_scope is not valid JSON") from error
    if not isinstance(value, dict):
        raise FilesScopeError("files_scope must be an object")
    allowed = value.get("allowed_paths", [])
    denied = value.get("denied_paths", [])
    if not isinstance(allowed, list) or not isinstance(denied, list) or len(allowed) > 256 or len(denied) > 256:
        raise FilesScopeError("scope path lists are invalid or too large")
    return {
        "version": 1,
        "allowed_paths": sorted(set(normalize_pattern(item) for item in allowed)),
        "denied_paths": sorted(set(normalize_pattern(item) for item in denied)),
        "read_permissions": value.get("read_permissions") is True,
        "write_permissions": value.get("write_permissions") is True,
        "delete_permissions": value.get("delete_permissions") is True,
    }


def authorize(scope: Any, path: str, operation: str) -> ScopeDecision:
    if isinstance(scope, dict) and isinstance(scope.get("constraints"), list):
        decisions = [authorize(item, path, operation) for item in scope["constraints"]]
        failed = next((item for item in decisions if not item.allowed), None)
        if failed:
            return failed
        return decisions[0] if decisions else ScopeDecision(False, "", "empty scope constraints")
    try:
        normalized = normalize_path(path)
        policy = normalize_scope(scope)
    except FilesScopeError as error:
        return ScopeDecision(False, "", str(error))
    permission = {
        "read": "read_permissions",
        "list": "read_permissions",
        "write": "write_permissions",
        "delete": "delete_permissions",
    }.get(operation)
    if permission is None:
        return ScopeDecision(False, normalized, "unknown file operation")
    if not policy[permission]:
        return ScopeDecision(False, normalized, f"{operation} permission is not granted")
    if any(_matches(normalized, pattern) for pattern in policy["denied_paths"]):
        return ScopeDecision(False, normalized, "path matches a denied pattern")
    if operation == "list":
        prefix = "" if normalized == "." else normalized.rstrip("/") + "/"
        if any(_matches(normalized, pattern) or normalized == "." or pattern.startswith(prefix)
               for pattern in policy["allowed_paths"]):
            return ScopeDecision(True, normalized)
        return ScopeDecision(False, normalized, "directory is outside the allowed scope")
    if not any(_matches(normalized, pattern) for pattern in policy["allowed_paths"]):
        return ScopeDecision(False, normalized, "path is outside the allowed scope")
    return ScopeDecision(True, normalized)


def narrow_scope(parent: Any, child: Any | None = None) -> dict:
    """Represent child authorization as a conjunction, preventing expansion."""
    parent_scope = normalize_scope(parent)
    if child is None:
        return parent_scope
    child_scope = normalize_scope(child)
    return {
        "version": 1,
        "constraints": [parent_scope, child_scope],
        "allowed_paths": child_scope["allowed_paths"],
        "denied_paths": sorted(set(parent_scope["denied_paths"] + child_scope["denied_paths"])),
        "read_permissions": parent_scope["read_permissions"] and child_scope["read_permissions"],
        "write_permissions": parent_scope["write_permissions"] and child_scope["write_permissions"],
        "delete_permissions": parent_scope["delete_permissions"] and child_scope["delete_permissions"],
    }


def record_decision(db, *, tenant_id: str, run_id: str | None, task_id: str | None,
                    worktree_id: str | None, device_id: str | None,
                    operation: str, decision: ScopeDecision) -> None:
    """Persist relative-path allow/deny evidence; never store device paths."""
    db.execute(
        "INSERT INTO file_scope_audit(tenant_id,agent_run_id,task_id,worktree_id,device_id,"
        "operation,normalized_path,decision,rejection_reason) VALUES(?,?,?,?,?,?,?,?,?)",
        (tenant_id, run_id, task_id, worktree_id, device_id, operation,
         decision.normalized_path[:4096], "allow" if decision.allowed else "deny",
         (decision.reason or "")[:500]),
    )
