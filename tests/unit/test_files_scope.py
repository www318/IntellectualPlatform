from services.agent_runtime.files_scope import authorize, narrow_scope, normalize_scope


def _scope(**updates):
    return normalize_scope({
        "allowed_paths": ["src/**", "README.md"],
        "denied_paths": [],
        "read_permissions": True,
        "write_permissions": True,
        "delete_permissions": False,
        **updates,
    })


def test_file_scope_supports_exact_directory_and_glob_patterns():
    scope = _scope(allowed_paths=["README.md", "src", "tests/**/*.py"])
    assert authorize(scope, "README.md", "read").allowed
    assert authorize(scope, "src/deep/module.ts", "write").allowed
    assert authorize(scope, "tests/api/test_route.py", "read").allowed
    assert not authorize(scope, "tests/notes.txt", "read").allowed


def test_file_scope_denies_take_precedence_and_permissions_are_operation_specific():
    scope = _scope(allowed_paths=["src/**"], denied_paths=["src/secrets/**"])
    assert not authorize(scope, "src/secrets/key.txt", "read").allowed
    assert authorize(scope, "src/app.py", "write").allowed
    assert not authorize(scope, "src/app.py", "delete").allowed


def test_file_scope_rejects_absolute_traversal_and_unknown_operations():
    scope = _scope()
    assert not authorize(scope, "../secret", "read").allowed
    assert not authorize(scope, "/etc/passwd", "read").allowed
    assert not authorize(scope, "src/a.py", "rename").allowed


def test_child_scope_is_intersected_with_parent():
    parent = _scope(allowed_paths=["src/**", "tests/**"])
    child = _scope(allowed_paths=["tests/**"], write_permissions=False)
    narrowed = narrow_scope(parent, child)
    assert authorize(narrowed, "tests/unit/a.py", "read").allowed
    assert not authorize(narrowed, "src/a.py", "read").allowed
    assert not authorize(narrowed, "tests/unit/a.py", "write").allowed
