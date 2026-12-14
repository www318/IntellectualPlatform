"""导入分层契约（P2-1）的回归测试。

三层保证：

* 仓库当前状态通过 ``scripts/check_import_layers.py``（packages 不再反向引用
  services，services 分层与归层完整）。
* 检查器本身能抓住反向依赖、向上依赖、同层违规、未归层新包、共享模块依赖，
  并且支持 ``from services import x`` 这类展开写法。
* 让 ``packages`` 在干净进程中独立导入不会拉起任何 ``services.*`` 模块。

构造最小仓库用 ``tmp_path``，不触碰真实服务代码，也不连接数据库。
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts.check_import_layers import ConfigError, check, load_config, main

ROOT = Path(__file__).resolve().parents[1]

BASE_CONFIG = """\
[tool.ipx.import_layers]
source_roots = ["packages", "services"]
shared_modules = ["services.shared"]

[[tool.ipx.import_layers.forbidden]]
importer = "packages"
imported = "services"
reason = "测试：packages 不得反向依赖 services"

[[tool.ipx.import_layers.forbidden]]
importer = "services"
imported = "web"
reason = "测试：services 不得依赖 web"

[[tool.ipx.import_layers.layers]]
name = "foundation"
allow_same_layer = false
members = ["services.base", "services.base_extra"]

[[tool.ipx.import_layers.layers]]
name = "core"
allow_same_layer = true
members = ["services.app", "services.jobs"]

[[tool.ipx.import_layers.layers]]
name = "edge"
allow_same_layer = false
members = ["services.entry", "services.worker"]
"""

PACKAGES = [
    "services.base",
    "services.base_extra",
    "services.app",
    "services.jobs",
    "services.entry",
    "services.worker",
]


def _write(root: Path, relative: str, content: str = "") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _make_repo(tmp_path: Path, config: str = BASE_CONFIG) -> Path:
    _write(tmp_path, "pyproject.toml", config)
    for package in PACKAGES:
        _write(tmp_path, f"{package.replace('.', '/')}/__init__.py", "")
    _write(tmp_path, "packages/lib/__init__.py", "")
    _write(tmp_path, "services/shared.py", "VALUE = 1\n")
    return tmp_path


def _rules(report, rule: str) -> list:
    return [violation for violation in report.violations if violation.rule == rule]


def test_repository_contract_passes():
    report = check(ROOT)
    assert report.ok, [violation.render() for violation in report.violations]
    assert report.files_scanned > 400
    assert report.imports_checked > 1000


def test_repository_layers_cover_every_service_package():
    config = load_config(ROOT / "pyproject.toml")
    assigned = set(config.owner_to_layer)
    actual = {
        f"services.{path.name}"
        for path in (ROOT / "services").iterdir()
        if path.is_dir() and (path / "__init__.py").is_file()
    }
    assert assigned == actual
    assert config.layers[0].name == "foundation"
    assert config.layers[0].allow_same_layer is False
    assert "services.harness_kernel" in assigned
    # P2-1：基础层当前没有任何服务依赖，必须保持封闭。
    foundation = [m for m in config.layers[0].members]
    assert "services.api" not in foundation
    assert any(member == "services.api" for member in config.layers[1].members)


def test_packages_to_services_reverse_reference_fails(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "packages/lib/__init__.py", "from services.app import thing\n")
    _write(tmp_path, "services/app/__init__.py", "thing = 1\n")
    report = check(root)
    assert not report.ok
    violations = _rules(report, "forbidden")
    assert [v.location for v in violations] == ["packages/lib/__init__.py:1"]
    assert "packages 不得导入 services" in violations[0].message


def test_from_services_import_expansion_is_caught(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "packages/lib/__init__.py", "from services import app\n")
    report = check(root)
    assert [v.rule for v in report.violations] == ["forbidden"]
    assert "services.app" in report.violations[0].message


def test_relative_import_escape_from_packages_resolves_to_services(tmp_path: Path):
    """``packages`` 无法用相对导入逃逸到 services；越界相对导入会被明确拒绝。"""
    root = _make_repo(tmp_path)
    _write(tmp_path, "packages/lib/__init__.py", "from ...services import app\n")
    report = check(root)
    assert any(v.rule == "unresolved-relative" for v in report.violations)


def test_foundation_cannot_import_higher_layer(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/base/helper.py", "from services.app import thing\n")
    _write(tmp_path, "services/app/__init__.py", "thing = 1\n")
    report = check(root)
    violations = _rules(report, "layers.upward")
    assert len(violations) == 1
    assert violations[0].location == "services/base/helper.py:1"
    assert "foundation" in violations[0].message and "core" in violations[0].message


def test_edge_cannot_import_itself_and_cannot_go_up(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/entry/run.py", "import services.worker\n")
    report = check(root)
    violations = _rules(report, "layers.same-layer")
    assert [v.location for v in violations] == ["services/entry/run.py:1"]
    # 从上往下（edge → foundation）始终允许。
    _write(tmp_path, "services/entry/run.py", "from services.base import helper\n")
    _write(tmp_path, "services/base/helper.py", "helper = 1\n")
    assert check(root).ok


def test_foundation_members_cannot_import_each_other(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/base/helper.py", "import services.base_extra\n")
    report = check(root)
    assert [v.location for v in _rules(report, "layers.same-layer")] == ["services/base/helper.py:1"]


def test_core_same_layer_imports_are_allowed_for_now(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/app/worker.py", "from services.jobs import runner\n")
    _write(tmp_path, "services/jobs/__init__.py", "runner = None\n")
    report = check(root)
    assert report.ok, [violation.render() for violation in report.violations]


def test_from_dot_relative_import_is_resolved(tmp_path: Path):
    root = _make_repo(tmp_path)
    # services/app/x.py: from .. import jobs → services.jobs（同层 core，允许）
    _write(tmp_path, "services/app/x.py", "from .. import jobs\n")
    # services/app/y.py: from ..base import helper → services.base（向下，允许）
    _write(tmp_path, "services/base/helper.py", "helper = 1\n")
    _write(tmp_path, "services/app/y.py", "from ..base import helper\n")
    assert check(root).ok


def test_importing_shared_module_is_allowed_from_any_layer(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/base/helper.py", "from services.shared import VALUE\n")
    _write(tmp_path, "services/entry/run.py", "import services.shared\n")
    assert check(root).ok


def test_shared_module_must_not_depend_on_any_service(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/shared.py", "from services.app import thing\n")
    report = check(root)
    violations = _rules(report, "shared_modules.dependency")
    assert [v.location for v in violations] == ["services/shared.py:1"]
    assert "services.shared" in violations[0].message


def test_unassigned_new_service_package_fails(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/orphan/__init__.py", "")
    report = check(root)
    violations = _rules(report, "layers.coverage")
    assert [v.location for v in violations] == ["services/orphan/__init__.py"]
    assert "services.orphan" in violations[0].message


def test_declared_but_missing_layer_member_fails(tmp_path: Path):
    root = _make_repo(tmp_path)
    config = BASE_CONFIG.replace('"services.worker"', '"services.worker", "services.ghost"')
    _write(tmp_path, "pyproject.toml", config)
    report = check(root)
    assert any(v.rule == "layers.member" and "services.ghost" in v.message for v in report.violations)


def test_services_cannot_import_client_roots(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "services/app/page.py", "import web.app\n")
    report = check(root)
    violations = _rules(report, "forbidden")
    assert [v.location for v in violations] == ["services/app/page.py:1"]
    assert "services 不得导入 web" in violations[0].message


def test_cli_exit_codes(tmp_path: Path, capsys):
    root = _make_repo(tmp_path)
    assert main(["--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "导入分层检查通过" in out
    assert "foundation[2" in out

    _write(tmp_path, "packages/lib/__init__.py", "import services.app\n")
    assert main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert "导入分层检查失败" in captured.err
    assert "[forbidden]" in captured.err


def test_missing_config_section_raises_config_error(tmp_path: Path):
    root = _make_repo(tmp_path)
    _write(tmp_path, "pyproject.toml", "[project]\nname = 'x'\n")
    with pytest.raises(ConfigError):
        load_config(root / "pyproject.toml")
    assert main(["--root", str(root)]) == 2


def test_overlapping_layer_members_raise_config_error(tmp_path: Path):
    root = _make_repo(tmp_path)
    broken = BASE_CONFIG.replace(
        'members = ["services.base", "services.base_extra"]',
        'members = ["services.base", "services.base_extra", "services.app"]',
    )
    _write(tmp_path, "pyproject.toml", broken)
    with pytest.raises(ConfigError, match="重复分层"):
        load_config(root / "pyproject.toml")


def test_packages_import_without_loading_services():
    """反向引用修复后，packages 中受影响的模块可在不加载 services 时导入。"""
    code = textwrap.dedent(
        """
        import sys

        import packages.plugin_spec.adapters
        import packages.connector_hub.registry
        import packages.connector_hub.connectors.web.connector
        import packages.connector_hub.connectors.web.models
        import packages.connector_hub.connectors.web.normalizer
        import packages.harness_contracts
        import packages.browser_contract
        import packages.fact_extraction

        loaded = sorted(
            name for name in sys.modules if name == "services" or name.startswith("services.")
        )
        assert not loaded, loaded
        print("packages-import-clean")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "packages-import-clean" in result.stdout
