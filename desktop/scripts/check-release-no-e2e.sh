#!/usr/bin/env bash
# BW-11-08：Release 门禁——确认 E2E 调试桥没有进入生产构建。
#
# 调试桥的实现被 `#[cfg(debug_assertions)]` 编译掉，Release 构建里只剩一个
# 直接拒绝的桩。本脚本校验两件事：
#   1. Release 构建可以通过编译（cfg 分支没有破坏生产构建）。
#   2. Release 产物里不包含任何 调试桥专用标记（说明实现确实被编译掉）。
#
# 用法：bash desktop/scripts/check-release-no-e2e.sh [已打包的可执行文件]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tauri_dir="$(cd "$here/../src-tauri" && pwd)"
if (( $# > 1 )); then
  echo "用法: $0 [Release 可执行文件]" >&2
  exit 2
fi
if (( $# == 0 )); then
  cd "$tauri_dir"

  echo "== 1/2 编译 Release 库 =="
  cargo build --release --lib
else
  echo "== 1/2 核对指定 Release 产物 $1 =="
fi

echo "== 2/2 检查 Release 产物不含 调试桥专用标记 =="
# 调试构建专有的动作名与控制通道常量；Release 里出现任意一个都说明实现没有被编译掉。
# agent_navigate 和 set_settings 也是生产 Rust 符号，budget.snapshot 是正式同步协议。
forbidden=(
  "simulate_interrupt"
  "user_navigate"
  "budget_push"
  "proxy_audit"
  "nav_integrity"
  "reset_tabs"
  "panel_show"
  "x-ipx-e2e-token"
  "IPX_E2E_CONTROL_FILE"
)

found=0
# 在 release 依赖产物里搜索（库 + 最终二进制）。
targets=()
if (( $# )); then
  targets+=("$1")
else
  while IFS= read -r file; do targets+=("$file"); done < <(
    find "$tauri_dir/target/release" -maxdepth 2 -type f \
      \( -name "ipx-desktop" -o -name "libipx_desktop*.rlib" -o -name "libipx_desktop*.so" \) \
      2>/dev/null || true
  )
fi

if [ ${#targets[@]} -eq 0 ]; then
  echo "未找到 Release 产物，无法校验。"
  exit 1
fi

for file in "${targets[@]}"; do
  # grep -q 提前退出可能导致 strings 收到 SIGPIPE，pipefail 会把命中误判为未命中。
  if [[ ! -s "$file" ]] || ! matches=$(strings "$file" | awk '
    BEGIN { for (i=1; i<ARGC; i++) { terms[i]=ARGV[i]; delete ARGV[i] } }
    { for (i in terms) if (index($0, terms[i])) { print terms[i]; delete terms[i] } }
  ' "${forbidden[@]}"); then
    echo "无法读取 Release 产物 $file" >&2
    exit 1
  fi
  if [[ -n "$matches" ]]; then
    echo "FAIL: Release 产物 $file 含有 调试桥专用标记：$matches"
    found=1
  fi
done

if [ "$found" -ne 0 ]; then
  echo "Release 门禁失败：调试桥实现进入了生产构建。"
  exit 1
fi

echo "PASS: Release 构建不含 E2E 调试桥实现。"
