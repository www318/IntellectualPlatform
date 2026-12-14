#!/usr/bin/env python3
"""生成 / 校验 k8s 的 `ipx-migrations` ConfigMap（deployments/k8s/20-migrations-configmap.yaml）。

源：deployments/postgres/migrations/V*.sql（唯一事实来源）。
ipx-migrate Job（deployments/k8s/04-jobs.yaml）把本 ConfigMap 挂到 /flyway/sql 执行。
identity 镜像内也带同一份 SQL，但集群里必须有一份独立于镜像的 ConfigMap 供 Job 使用，
且不能手工维护 145 个 key，否则很容易与迁移目录漂移。

用法：
  python3 scripts/sync_k8s_migrations.py           # 重新生成（覆盖）
  python3 scripts/sync_k8s_migrations.py --check   # 只校验，不写文件；不一致退出 1
  python3 scripts/sync_k8s_migrations.py --root /path/to/repo

输出是确定性的（按文件名排序、无时间戳、无主机信息），所以 `--check` 可以在 CI 里当
drift 检查。kubectl 客户端 apply 对 >256KiB 的 ConfigMap 会因 last-applied-configuration
注解超限而失败，请用 `kubectl apply --server-side -f`（README 有说明）；Kubernetes 对
单个 ConfigMap 的硬上限是 1MiB，脚本会检查。

只依赖 Python 3 标准库。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = Path("deployments/postgres/migrations")
OUTPUT_FILE = Path("deployments/k8s/20-migrations-configmap.yaml")
CONFIGMAP_NAME = "ipx-migrations"
NAMESPACE = "ipx"
MAX_CONFIGMAP_BYTES = 1024 * 1024  # Kubernetes etcd request limit for one object

HEADER = """\
# 由 scripts/sync_k8s_migrations.py 从 deployments/postgres/migrations/V*.sql 生成。
# 请勿手工编辑；改迁移后运行 `python3 scripts/sync_k8s_migrations.py` 重新生成，
# 用 `python3 scripts/sync_k8s_migrations.py --check` 或 `make k8s-validate` 检查漂移。
# 该 ConfigMap 约 0.5MiB：必须 `kubectl apply --server-side -f deployments/k8s` 应用，
# 客户端 apply 的 last-applied-configuration 注解（256KiB）会超限。
apiVersion: v1
kind: ConfigMap
metadata:
  name: ipx-migrations
  namespace: ipx
  labels:
    app.kubernetes.io/part-of: ipx
data:
"""


def migration_files(root: Path) -> list[Path]:
    directory = root / MIGRATIONS_DIR
    if not directory.is_dir():
        raise SystemExit(f"migration directory not found: {directory}")
    files = sorted(directory.glob("V*.sql"), key=lambda p: p.name)
    if not files:
        raise SystemExit(f"no V*.sql migrations found under {directory}")
    if len({p.name for p in files}) != len(files):
        raise SystemExit("duplicate migration file names")
    return files


def render(root: Path) -> tuple[str, int]:
    """Return (yaml_text, number_of_files)."""
    files = migration_files(root)
    chunks: list[str] = [HEADER]
    for path in files:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SystemExit(f"{path}: not valid UTF-8: {exc}") from exc
        if "\r" in text:
            raise SystemExit(f"{path.name}: CRLF line endings are not supported; normalize to LF")
        if "\x00" in text:
            raise SystemExit(f"{path.name}: NUL byte is not allowed")
        # 选择 chomping 指示符，保证 block scalar 解析后与原文件逐字节一致。
        if text.endswith("\n\n"):
            indicator = "|+"
        elif text.endswith("\n"):
            indicator = "|"
        else:
            indicator = "|-"
        body = text[:-1] if text.endswith("\n") else text
        # 块标量内容缩进必须深于 key 的 2 空格：每条内容行前加 4 空格（多出的 2 空格
        # 成为 common indentation 被剥离）；空行保持为空行（不写尾随空格）。
        indented = "\n".join(("    " + line) if line else "" for line in body.split("\n"))
        key = path.name
        if not key.replace("_", "").replace(".", "").isalnum():
            raise SystemExit(f"unexpected migration filename (needs quoting logic): {key}")
        chunks.append(f"  {key}: {indicator}\n{indented}\n")
    yaml_text = "".join(chunks)
    # ConfigMap data 体积估算：所有 value 的字节数之和（Kubernetes 限制为 1MiB）。
    data_bytes = sum((root / MIGRATIONS_DIR / p.name).stat().st_size for p in files)
    if data_bytes >= MAX_CONFIGMAP_BYTES:
        raise SystemExit(
            f"migration data is {data_bytes} bytes, exceeds the 1MiB ConfigMap limit; "
            "split the ConfigMap or move migrations into an image/object store"
        )
    return yaml_text, len(files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root")
    parser.add_argument("--check", action="store_true", help="verify no drift; do not write")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    yaml_text, count = render(root)
    output = root / OUTPUT_FILE
    if args.check:
        if not output.is_file():
            print(f"FAIL: {output} is missing; run python3 scripts/sync_k8s_migrations.py", file=sys.stderr)
            return 1
        current = output.read_text(encoding="utf-8")
        if current != yaml_text:
            print(
                f"FAIL: {OUTPUT_FILE} is out of date with {MIGRATIONS_DIR} "
                "({count} migrations); run: python3 scripts/sync_k8s_migrations.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {OUTPUT_FILE} matches {count} migration files")
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(yaml_text, encoding="utf-8")
    print(f"wrote {OUTPUT_FILE}: {count} migrations, {len(yaml_text.encode('utf-8'))} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
