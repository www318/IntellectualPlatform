//! Device-side enforcement for server-issued Agent file scopes.
//! Scope parsing is intentionally fail-closed; this module only receives a
//! bounded JSON payload from the authenticated device gateway.
use serde_json::Value;

fn normalize_path(path: &str) -> Result<String, String> {
    if path.contains('\0') || path.starts_with('/') || path.as_bytes().get(1) == Some(&b':') {
        return Err("path must be a relative path".into());
    }
    let path = path.replace('\\', "/");
    let mut parts = Vec::new();
    for part in path.split('/') {
        match part {
            "" | "." => {}
            ".." => return Err("path traversal is not allowed".into()),
            value => parts.push(value),
        }
    }
    Ok(if parts.is_empty() { ".".into() } else { parts.join("/") })
}

fn wildcard_inner(pattern: &[u8], path: &[u8], i: usize, j: usize,
                  memo: &mut std::collections::HashMap<(usize, usize), bool>) -> bool {
    if let Some(result) = memo.get(&(i, j)) { return *result; }
    let result = wildcard_compute(pattern, path, i, j, memo);
    memo.insert((i, j), result);
    result
}

fn wildcard_compute(pattern: &[u8], path: &[u8], i: usize, j: usize,
                    memo: &mut std::collections::HashMap<(usize, usize), bool>) -> bool {
    if i == pattern.len() { return j == path.len(); }
    if pattern.get(i..i + 2) == Some(b"**") {
        let next = i + 2;
        if pattern.get(next) == Some(&b'/') {
            if wildcard_inner(pattern, path, next + 1, j, memo) { return true; }
            let mut k = j;
            while k < path.len() {
                if wildcard_inner(pattern, path, i, k + 1, memo) { return true; }
                k += 1;
            }
            return false;
        }
        if wildcard_inner(pattern, path, next, j, memo) { return true; }
        return j < path.len() && wildcard_inner(pattern, path, i, j + 1, memo);
    }
    match pattern[i] {
        b'*' => wildcard_inner(pattern, path, i + 1, j, memo)
            || (j < path.len() && path[j] != b'/' && wildcard_inner(pattern, path, i, j + 1, memo)),
        b'?' => j < path.len() && path[j] != b'/' && wildcard_inner(pattern, path, i + 1, j + 1, memo),
        byte => j < path.len() && byte == path[j] && wildcard_inner(pattern, path, i + 1, j + 1, memo),
    }
}

fn wildcard(pattern: &[u8], path: &[u8], i: usize, j: usize) -> bool {
    wildcard_inner(pattern, path, i, j, &mut std::collections::HashMap::new())
}

fn matches(path: &str, pattern: &str) -> bool {
    let normalized = match normalize_path(pattern) { Ok(value) => value, Err(_) => return false };
    wildcard(normalized.as_bytes(), path.as_bytes(), 0, 0)
        || normalized.strip_suffix("/**").is_some_and(|base| path == base)
        || (!normalized.contains('*') && !normalized.contains('?')
            && path.starts_with(&(normalized + "/")))
}

fn strings<'a>(value: &'a Value, key: &str) -> Option<Vec<&'a str>> {
    let values: Vec<&str> = value.get(key)?.as_array()?.iter().map(Value::as_str).collect::<Option<_>>()?;
    if values.len() > 256 || values.iter().any(|pattern| pattern.len() > 512) { return None; }
    Some(values)
}

fn decide(scope: &Value, path: &str, operation: &str) -> Result<(), String> {
    if let Some(constraints) = scope.get("constraints").and_then(Value::as_array) {
        if constraints.is_empty() { return Err("empty file scope constraints".into()); }
        for constraint in constraints { decide(constraint, path, operation)?; }
        return Ok(());
    }
    let permission = match operation {
        "read" | "list" => "read_permissions",
        "write" => "write_permissions",
        "delete" => "delete_permissions",
        _ => return Err("unknown file operation".into()),
    };
    if scope.get(permission).and_then(Value::as_bool) != Some(true) {
        return Err(format!("{operation} permission is not granted"));
    }
    let denied = strings(scope, "denied_paths").ok_or("invalid denied_paths")?;
    if denied.iter().any(|pattern| matches(path, pattern)) {
        return Err("path matches a denied pattern".into());
    }
    if operation == "list" {
        let allowed = strings(scope, "allowed_paths").ok_or("invalid allowed_paths")?;
        let prefix = if path == "." { String::new() } else { format!("{}/", path.trim_end_matches('/')) };
        if allowed.iter().any(|pattern| path == "." || matches(path, pattern) || pattern.starts_with(&prefix)) {
            return Ok(());
        }
        return Err("directory is outside the allowed scope".into());
    }
    let allowed = strings(scope, "allowed_paths").ok_or("invalid allowed_paths")?;
    if allowed.iter().any(|pattern| matches(path, pattern)) { Ok(()) }
    else { Err("path is outside the allowed scope".into()) }
}

pub fn authorize(scope: &Value, path: &str, operation: &str) -> Result<String, String> {
    if path.len() > 4096 { return Err("path is too long".into()); }
    let normalized = normalize_path(path)?;
    decide(scope, &normalized, operation)?;
    Ok(normalized)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn scope(allow: &[&str], deny: &[&str]) -> Value {
        json!({"allowed_paths":allow,"denied_paths":deny,
            "read_permissions":true,"write_permissions":true,"delete_permissions":false})
    }

    #[test]
    fn enforces_exact_directory_glob_and_deny_precedence() {
        let rules = scope(&["README.md", "src", "tests/**/*.rs"], &["src/secrets/**"]);
        assert!(authorize(&rules, "README.md", "read").is_ok());
        assert!(authorize(&rules, "src/deep/lib.rs", "write").is_ok());
        assert!(authorize(&rules, "tests/unit/a.rs", "read").is_ok());
        assert!(authorize(&rules, "src/secrets/key", "read").is_err());
        assert!(authorize(&rules, "tests/notes.txt", "read").is_err());
        assert!(authorize(&rules, "src/a.rs", "delete").is_err());
    }

    #[test]
    fn rejects_traversal_and_requires_every_parent_constraint() {
        let parent = scope(&["src/**"], &[]);
        let child = scope(&["tests/**"], &[]);
        let combined = json!({"constraints":[parent,child]});
        assert!(authorize(&combined, "src/a.rs", "read").is_err());
        assert!(authorize(&combined, "../src/a.rs", "read").is_err());
    }
}
