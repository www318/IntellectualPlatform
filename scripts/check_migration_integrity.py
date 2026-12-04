#!/usr/bin/env python3
"""迁移完整性检查：并行工作流抢版本号、镜像目录不同步、历史迁移被改写。

这个脚本是迁移治理的强制执行点。它检查六件事，任何一项不通过都以非零退出码
结束，CI 会因此失败：

1. 文件名与版本号：``V<digits>__<description>.sql``，版本号按数字解析。
2. 全局版本唯一：同一个目录内不允许两个文件共用一个版本号。
3. 双迁移目录一致：``services/identity-java`` 必须是 PostgreSQL 目录的镜像，
   文件集合与字节内容都要一致。
4. ``REQUIRED_SCHEMA_VERSION`` 等于磁盘上的最大版本号。
5. 迁移文件必须纳入 Git；已提交的历史迁移不允许被修改或删除。
6. 数据库结构与迁移历史一致（需要 ``--database-url``）：已应用的版本必须在
   磁盘上存在，磁盘上不比最大已应用版本更新的迁移必须全部已应用。

只读检查，不修改任何文件，也不连接数据库除非显式给了 ``--database-url``。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON_MIGRATIONS = ROOT / "deployments" / "postgres" / "migrations"
JAVA_MIGRATIONS = ROOT / "services" / "identity-java" / "src" / "main" / "resources" / "db" / "migration"
DATABASE_MODULE = ROOT / "services" / "api" / "database.py"

MIGRATION_NAME = re.compile(r"^V(\d+)__[A-Za-z0-9_]+\.sql$")
REQUIRED_VERSION = re.compile(r"^REQUIRED_SCHEMA_VERSION\s*=\s*(\d+)\s*$", re.MULTILINE)


class Report:
    """收集违规项。检查要一次跑完再报告，不要遇到第一个问题就退出。"""

    def __init__(self) -> None:
        self.failures: list[str] = []
        self.notes: list[str] = []

    def fail(self, message: str) -> None:
        self.failures.append(message)

    def note(self, message: str) -> None:
        self.notes.append(message)


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return result.stdout


def _versions(directory: Path, report: Report) -> dict[int, Path]:
    found: dict[int, Path] = {}
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_NAME.match(path.name)
        if match is None:
            report.fail(f"{_rel(path)}：文件名不符合 V<数字>__<描述>.sql")
            continue
        version = int(match.group(1))
        if version in found:
            report.fail(
                f"版本号重复：{_rel(found[version])} 与 {_rel(path)} 都是 V{version}"
            )
            continue
        found[version] = path
    return found


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def check_names_and_uniqueness(report: Report) -> tuple[dict[int, Path], dict[int, Path]]:
    python_versions = _versions(PYTHON_MIGRATIONS, report)
    java_versions = _versions(JAVA_MIGRATIONS, report)
    return python_versions, java_versions


def check_mirror(report: Report, python_versions: dict[int, Path], java_versions: dict[int, Path]) -> None:
    only_python = sorted(set(python_versions) - set(java_versions))
    only_java = sorted(set(java_versions) - set(python_versions))
    for version in only_python:
        report.fail(f"V{version} 只存在于 {_rel(PYTHON_MIGRATIONS)}，缺少 Java 镜像")
    for version in only_java:
        report.fail(f"V{version} 只存在于 {_rel(JAVA_MIGRATIONS)}，缺少 PostgreSQL 源文件")
    for version in sorted(set(python_versions) & set(java_versions)):
        left, right = python_versions[version], java_versions[version]
        if left.name != right.name:
            report.fail(f"V{version} 两个目录的文件名不一致：{left.name} / {right.name}")
        elif left.read_bytes() != right.read_bytes():
            report.fail(f"V{version} 两个目录的内容不一致：{_rel(left)} / {_rel(right)}")


def check_required_version(report: Report, python_versions: dict[int, Path]) -> None:
    if not python_versions:
        report.fail("没有找到任何迁移文件")
        return
    source = DATABASE_MODULE.read_text(encoding="utf-8")
    match = REQUIRED_VERSION.search(source)
    if match is None:
        report.fail(f"无法从 {_rel(DATABASE_MODULE)} 解析 REQUIRED_SCHEMA_VERSION")
        return
    required = int(match.group(1))
    latest = max(python_versions)
    if required != latest:
        report.fail(
            f"REQUIRED_SCHEMA_VERSION={required}，但磁盘上最大迁移版本是 V{latest}"
        )


def check_git_tracking(report: Report) -> None:
    tracked = set(
        line.strip()
        for line in _git("ls-files", "--", str(PYTHON_MIGRATIONS.relative_to(ROOT)),
                         str(JAVA_MIGRATIONS.relative_to(ROOT))).splitlines()
        if line.strip()
    )
    for directory in (PYTHON_MIGRATIONS, JAVA_MIGRATIONS):
        for path in sorted(directory.glob("*.sql")):
            relative = _rel(path)
            if relative not in tracked:
                report.fail(f"{relative} 未纳入 Git：迁移文件必须提交后才能被其他工作流看到")
    # 已提交的历史迁移不允许被改写或删除：改写会让「已应用」与「磁盘」永久分叉。
    for args in (("diff", "--name-only", "HEAD"), ("diff", "--cached", "--name-only")):
        for line in _git(*args, "--", str(PYTHON_MIGRATIONS.relative_to(ROOT)),
                         str(JAVA_MIGRATIONS.relative_to(ROOT))).splitlines():
            name = line.strip()
            if name:
                report.fail(f"已提交的迁移被修改或删除：{name}")


def check_history(report: Report, database_url: str, python_versions: dict[int, Path]) -> None:
    import psycopg

    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank")
        applied = [int(row[0]) for row in cursor.fetchall() if row[0] is not None]
    if not applied:
        report.fail("flyway_schema_history 为空：数据库结构与迁移历史无法对照")
        return
    for version in applied:
        if version not in python_versions:
            report.fail(f"数据库已应用 V{version}，但磁盘上找不到对应迁移文件")
    highest = max(applied)
    for version in sorted(python_versions):
        if version <= highest and version not in applied:
            report.fail(f"V{version} 夹在已应用历史中间却未被应用：迁移历史被改写")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查迁移完整性")
    parser.add_argument("--database-url", help="用于对照 flyway_schema_history 的数据库")
    args = parser.parse_args(argv)

    report = Report()
    python_versions, java_versions = check_names_and_uniqueness(report)
    check_mirror(report, python_versions, java_versions)
    check_required_version(report, python_versions)
    check_git_tracking(report)
    if args.database_url:
        check_history(report, args.database_url, python_versions)

    for note in report.notes:
        print(f"note: {note}")
    if report.failures:
        print(f"迁移完整性检查失败（{len(report.failures)} 项）：", file=sys.stderr)
        for failure in report.failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    total = len(python_versions)
    print(f"迁移完整性检查通过：{total} 个迁移，双目录一致，版本唯一。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
