#!/usr/bin/env python3
"""导入分层与反向依赖检查（P2-1）。

契约唯一来源是 ``pyproject.toml`` 的 ``[tool.ipx.import_layers]``，本脚本只读
不写，任何违规以非零退出码结束，供 CI 直接调用。

检查三类规则：

1. ``forbidden``：底层不得反向依赖上层。当前配置禁止 ``packages`` 依赖
   ``services``（P2-1 的三处反向引用即由此类规则守住），也禁止
   ``packages``/``services`` 依赖 ``web``、``desktop`` 等客户端与脚本目录。
2. ``layers``：``services`` 内自下而上分层（foundation → core → edge）。
   上层可以依赖下层；同层是否允许互相导入由 ``allow_same_layer`` 控制。
   ``services`` 下每个带 ``__init__.py`` 的包必须且只能归属一层，新增包未
   显式归层会直接失败。``shared_modules`` 是不依赖任何服务包的顶层共享
   模块（``services.metrics``、``services.text_terms``），任意层都可导入。
3. 共享模块自身不得依赖任何服务包或同层成员。

已知边界：只做静态 ``import`` / ``from ... import`` 分析，不跟踪
``importlib.import_module``、``__import__`` 或字符串形式的模块名；没有把
``services`` 目录以外的第三方模块纳入分层。规则说明与现状（包括为什么
``core`` 允许同层引用）见 ``docs/engineering/dependency-layers.md``。
"""
from __future__ import annotations

import argparse
import ast
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
CONFIG_SECTION = ("tool", "ipx", "import_layers")
SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".mypy_cache", ".pytest_cache"}


class ConfigError(ValueError):
    """``[tool.ipx.import_layers]`` 缺失或格式不合法。"""


@dataclass(frozen=True)
class Forbidden:
    importer: str
    imported: str
    reason: str


@dataclass(frozen=True)
class Layer:
    name: str
    members: tuple[str, ...]
    allow_same_layer: bool
    description: str = ""


@dataclass(frozen=True)
class LayerConfig:
    source_roots: tuple[str, ...]
    shared_modules: tuple[str, ...]
    forbidden: tuple[Forbidden, ...]
    layers: tuple[Layer, ...]

    @property
    def owner_to_layer(self) -> dict[str, int]:
        return {member: index for index, layer in enumerate(self.layers) for member in layer.members}


@dataclass(frozen=True)
class Violation:
    rule: str
    location: str
    message: str

    def render(self) -> str:
        return f"[{self.rule}] {self.location}: {self.message}"


@dataclass
class Report:
    files_scanned: int = 0
    imports_checked: int = 0
    violations: list[Violation] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def fail(self, rule: str, location: str, message: str) -> None:
        self.violations.append(Violation(rule=rule, location=location, message=message))

    @property
    def ok(self) -> bool:
        return not self.violations


def load_config(config_path: Path) -> LayerConfig:
    """读取并校验分层契约；格式问题抛 :class:`ConfigError`。"""
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"无法读取 {config_path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{config_path} 不是合法 TOML: {exc}") from exc
    section: Any = raw
    for key in CONFIG_SECTION:
        if not isinstance(section, dict) or key not in section:
            raise ConfigError(f"{config_path} 缺少 [tool.ipx.import_layers] 配置")
        section = section[key]
    if not isinstance(section, dict):
        raise ConfigError("[tool.ipx.import_layers] 必须是表")

    source_roots = section.get("source_roots", ["packages", "services"])
    shared_modules = section.get("shared_modules", [])
    if not _is_str_list(source_roots) or not source_roots:
        raise ConfigError("source_roots 必须是非空字符串数组")
    if not _is_str_list(shared_modules):
        raise ConfigError("shared_modules 必须是字符串数组")
    for module in shared_modules:
        if not module.startswith("services.") or module.count(".") < 1:
            raise ConfigError(f"shared_modules 只接受 services.<模块>：{module!r}")

    forbidden: list[Forbidden] = []
    for index, item in enumerate(section.get("forbidden", [])):
        if not isinstance(item, dict):
            raise ConfigError(f"forbidden[{index}] 必须是表")
        importer, imported, reason = item.get("importer"), item.get("imported"), item.get("reason", "")
        if not isinstance(importer, str) or not isinstance(imported, str) or not isinstance(reason, str):
            raise ConfigError(f"forbidden[{index}] 需要字符串 importer/imported/reason")
        if not importer or not imported:
            raise ConfigError(f"forbidden[{index}] 的 importer/imported 不能为空")
        forbidden.append(Forbidden(importer=importer, imported=imported, reason=reason))

    layers: list[Layer] = []
    seen_names: set[str] = set()
    seen_members: set[str] = set()
    for index, item in enumerate(section.get("layers", [])):
        if not isinstance(item, dict):
            raise ConfigError(f"layers[{index}] 必须是表")
        name = item.get("name")
        members = item.get("members", [])
        allow_same_layer = item.get("allow_same_layer", True)
        description = item.get("description", "")
        if not isinstance(name, str) or not name:
            raise ConfigError(f"layers[{index}] 缺少 name")
        if not isinstance(allow_same_layer, bool):
            raise ConfigError(f"layers[{index}].allow_same_layer 必须是布尔值")
        if not _is_str_list(members):
            raise ConfigError(f"layers[{index}].members 必须是字符串数组")
        if not isinstance(description, str):
            raise ConfigError(f"layers[{index}].description 必须是字符串")
        if name in seen_names:
            raise ConfigError(f"层名重复：{name}")
        seen_names.add(name)
        for member in members:
            if not member.startswith("services.") or member.count(".") != 1:
                raise ConfigError(f"层 {name} 的成员必须是 services.<包名>：{member!r}")
            if member in seen_members:
                raise ConfigError(f"服务包被重复分层：{member}")
            seen_members.add(member)
        layers.append(
            Layer(
                name=name,
                members=tuple(members),
                allow_same_layer=allow_same_layer,
                description=description,
            )
        )
    overlap = seen_members & set(shared_modules)
    if overlap:
        raise ConfigError(f"服务包同时出现在 layers 与 shared_modules：{sorted(overlap)}")
    if not layers:
        raise ConfigError("layers 不能为空")
    return LayerConfig(
        source_roots=tuple(source_roots),
        shared_modules=tuple(shared_modules),
        forbidden=tuple(forbidden),
        layers=tuple(layers),
    )


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _iter_python_files(directory: Path) -> Iterable[Path]:
    for path in sorted(directory.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def _module_name(path: Path, repo_root: Path) -> str:
    parts = list(path.relative_to(repo_root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package_parts(path: Path, repo_root: Path) -> list[str]:
    # ``foo/__init__.py`` 与 ``foo/bar.py`` 的包目录都是去掉最后一段后的部分。
    parts = list(path.relative_to(repo_root).with_suffix("").parts)
    if parts:
        parts.pop()
    return parts


def extract_imports(path: Path, repo_root: Path) -> list[tuple[int, str]]:
    """返回 ``(行号, 规范化后的绝对模块目标)``；相对导入按所在包展开。"""
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise ConfigError(f"无法解析 {path.relative_to(repo_root)}: {exc}") from exc
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                package = _package_parts(path, repo_root)
                if node.level > len(package):
                    # 超出仓库根的相对导入本身无法解析；保留为带点目标让上层报错。
                    raw = "." * node.level + (node.module or "")
                    found.append((node.lineno, raw))
                    continue
                base = package[: len(package) - node.level + 1]
                if node.module:
                    base = base + node.module.split(".")
                base_name = ".".join(base)
            else:
                base_name = node.module or ""
            if not base_name:
                continue
            names = [alias.name for alias in node.names if alias.name != "*"]
            if base_name == "services" and names:
                # ``from services import api`` 的真实依赖是 services.api，而不是根包。
                found.extend((node.lineno, f"services.{name}") for name in names)
            else:
                found.append((node.lineno, base_name))
    return found


def _service_owner(target: str) -> str | None:
    parts = target.split(".")
    if len(parts) >= 2 and parts[0] == "services":
        return f"services.{parts[1]}"
    return None


def _top_level(target: str) -> str:
    return target.split(".", 1)[0]


def _matches(target: str, imported: str) -> bool:
    return target == imported or target.startswith(imported + ".")


def check(repo_root: Path, config_path: Path | None = None) -> Report:
    """对 ``repo_root`` 执行完整检查；配置或源码解析错误抛 :class:`ConfigError`。"""
    repo_root = repo_root.resolve()
    config_path = (config_path or repo_root / "pyproject.toml").resolve()
    config = load_config(config_path)
    report = Report()

    services_dir = repo_root / "services"
    if not services_dir.is_dir():
        raise ConfigError(f"找不到 services 目录：{services_dir}")
    actual_packages = {
        path.name for path in services_dir.iterdir() if path.is_dir() and (path / "__init__.py").is_file()
    }
    owner_to_layer = config.owner_to_layer
    assigned = {member.split(".", 1)[1] for member in owner_to_layer}

    for index, layer in enumerate(config.layers):
        for member in layer.members:
            short = member.split(".", 1)[1]
            if short not in actual_packages:
                report.fail(
                    "layers.member",
                    "pyproject.toml",
                    f"层 {layer.name} 声明的 {member} 在 services/ 下不存在",
                )
    for package in sorted(actual_packages - assigned):
        report.fail(
            "layers.coverage",
            f"services/{package}/__init__.py",
            f"新增服务包 services.{package} 未分层；请在 pyproject.toml 的 "
            "[tool.ipx.import_layers.layers] 中显式归类（并评估依赖方向）",
        )

    shared = set(config.shared_modules)
    for module in config.shared_modules:
        parts = module.split(".")
        rel = repo_root.joinpath(*parts)
        candidates = [rel.with_suffix(".py"), rel / "__init__.py"]
        if not any(candidate.is_file() for candidate in candidates):
            report.fail("shared_modules", "pyproject.toml", f"共享模块 {module} 不存在")
    shared_files: dict[str, Path] = {}
    for module in config.shared_modules:
        parts = module.split(".")
        rel = repo_root.joinpath(*parts)
        for candidate in (rel.with_suffix(".py"), rel / "__init__.py"):
            if candidate.is_file():
                shared_files[module] = candidate
                break

    files: list[Path] = []
    for source_root in config.source_roots:
        source_dir = repo_root / source_root
        if not source_dir.is_dir():
            report.fail("source_roots", "pyproject.toml", f"source_roots 声明的 {source_root}/ 不存在")
            continue
        files.extend(_iter_python_files(source_dir))

    # shared 模块自身的依赖先于一般分层规则检查。
    for module, path in sorted(shared_files.items()):
        rel = path.relative_to(repo_root).as_posix()
        importer_root = path.relative_to(repo_root).parts[0]
        report.files_scanned += 1
        for line, target in extract_imports(path, repo_root):
            report.imports_checked += 1
            location = f"{rel}:{line}"
            owner = _service_owner(target)
            if owner is not None and owner != module:
                report.fail(
                    "shared_modules.dependency",
                    location,
                    f"共享模块 {module} 不得依赖服务包 {owner}（目标 {target}）",
                )
            elif target == "services":
                report.fail(
                    "shared_modules.dependency",
                    location,
                    f"共享模块 {module} 不得从 services 根导入",
                )
            for rule in config.forbidden:
                if importer_root == rule.importer and _matches(target, rule.imported):
                    report.fail(
                        "forbidden",
                        location,
                        f"{rule.importer} 不得导入 {rule.imported}：{target}（{rule.reason}）",
                    )
                    break

    for path in files:
        rel = path.relative_to(repo_root).as_posix()
        if path in shared_files.values():
            continue
        importer_root = path.relative_to(repo_root).parts[0]
        report.files_scanned += 1
        for line, target in extract_imports(path, repo_root):
            report.imports_checked += 1
            location = f"{rel}:{line}"
            if target.startswith("."):
                report.fail(
                    "unresolved-relative",
                    location,
                    f"相对导入超出仓库根，无法解析：{target}",
                )
                continue

            for rule in config.forbidden:
                if importer_root == rule.importer and _matches(target, rule.imported):
                    report.fail(
                        "forbidden",
                        location,
                        f"{rule.importer} 不得导入 {rule.imported}：{target}（{rule.reason}）",
                    )
                    break

            if not (target == "services" or target.startswith("services.")):
                continue
            owner = _service_owner(target)
            if owner is None:
                if importer_root == "services":
                    report.fail(
                        "services-root-import",
                        location,
                        "禁止从 services 根导入；请导入具体的 services.<包>",
                    )
                continue
            if importer_root != "services":
                # packages → services 已由 forbidden 规则报告；其他根不在分层范围内。
                continue
            if owner in shared:
                continue

            importer_owner = _service_owner(_module_name(path, repo_root))
            if importer_owner is not None and importer_owner == owner:
                continue  # 包内部导入
            if importer_owner is None:
                report.fail(
                    "services-root-import",
                    location,
                    f"services 根模块不得依赖具体服务包 {owner}（目标 {target}）",
                )
                continue
            if importer_owner in shared:
                # 正常情况下 shared 文件已在前面单独扫描并跳过；这里兜底。
                report.fail(
                    "shared_modules.dependency",
                    location,
                    f"共享模块 {importer_owner} 不得依赖服务包 {owner}",
                )
                continue

            source_index = owner_to_layer.get(importer_owner)
            target_index = owner_to_layer.get(owner)
            if target_index is None:
                report.fail(
                    "layers.coverage",
                    location,
                    f"{owner} 未在 [tool.ipx.import_layers.layers] 中分层，无法判断依赖方向",
                )
                continue
            if source_index is None:
                report.fail(
                    "layers.coverage",
                    location,
                    f"导入方 {importer_owner} 未分层，无法判断依赖方向",
                )
                continue
            if target_index < source_index:
                continue  # 依赖更低的层：允许
            target_layer = config.layers[target_index]
            source_layer = config.layers[source_index]
            if target_index == source_index:
                if target_layer.allow_same_layer:
                    continue
                report.fail(
                    "layers.same-layer",
                    location,
                    f"{source_layer.name} 层不允许同层互相导入，但 {importer_owner} 导入了 "
                    f"{owner}（{target}）",
                )
            else:
                report.fail(
                    "layers.upward",
                    location,
                    f"{source_layer.name} 层不得依赖更高层 {target_layer.name}："
                    f"{importer_owner} → {owner}（{target}）",
                )

    return report


def describe(config: LayerConfig) -> str:
    parts = []
    for index, layer in enumerate(config.layers):
        same = "同层可互引" if layer.allow_same_layer else "同层禁止互引"
        parts.append(f"{layer.name}[{len(layer.members)}，{same}]")
    return " < ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查 services/packages 导入分层与反向依赖（P2-1）")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录（默认：脚本所在仓库）")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="包含 [tool.ipx.import_layers] 的 TOML（默认：<root>/pyproject.toml）",
    )
    parser.add_argument("--list", action="store_true", help="只打印分层与共享模块配置")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    config_path = (args.config or root / "pyproject.toml").resolve()
    try:
        config = load_config(config_path)
        if args.list:
            print(f"分层（自下而上）：{describe(config)}")
            for layer in config.layers:
                print(f"  {layer.name}: {', '.join(layer.members)}")
            print(f"共享模块：{', '.join(config.shared_modules)}")
            return 0
        report = check(root, config_path)
    except ConfigError as exc:
        print(f"导入分层检查配置错误：{exc}", file=sys.stderr)
        return 2

    if report.violations:
        print(f"导入分层检查失败（{len(report.violations)} 项违规）：", file=sys.stderr)
        for violation in report.violations:
            print(f"  - {violation.render()}", file=sys.stderr)
        return 1

    print(
        "导入分层检查通过："
        f"{describe(config)}；共享模块 {len(config.shared_modules)} 个；"
        f"禁止规则 {len(config.forbidden)} 条；扫描 {report.files_scanned} 个 Python 文件、"
        f"{report.imports_checked} 条 import，0 项违规。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
