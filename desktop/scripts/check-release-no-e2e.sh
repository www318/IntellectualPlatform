#!/usr/bin/env bash
# BW-11-08：Release 门禁——确认 E2E 调试桥没有进入生产构建。
#
# 调试桥的实现被 `#[cfg(debug_assertions)]` 编译掉，Release 构建里只剩一个
# 直接拒绝的桩。本脚本校验两件事：
#   1. Release 构建可以通过编译（cfg 分支没有破坏生产构建）。
#   2. Release 产物里不包含任何 E2E 动作字符串（说明实现确实被编译掉）。
#
# 用法：bash desktop/scripts/check-release-no-e2e.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tauri_dir="$(cd "$here/../src-tauri" && pwd)"
cd "$tauri_dir"

echo "== 1/2 编译 Release 库 =="
cargo build --release --lib

echo "== 2/2 检查 Release 产物不含 E2E 动作字符串 =="
# 调试构建专有的动作名与控制通道常量；Release 里出现任意一个都说明实现没有被编译掉。
forbidden=(
  "simulate_interrupt"
  "agent_navigate"
  "user_navigate"
  "budget_push"
  "set_settings"
  "browser-task.budget.snapshot"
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
while IFS= read -r file; do targets+=("$file"); done < <(
  find "$tauri_dir/target/release" -maxdepth 2 -type f \
    \( -name "ipx-desktop" -o -name "libipx_desktop*.rlib" -o -name "libipx_desktop*.so" \) \
    2>/dev/null || true
)

if [ ${#targets[@]} -eq 0 ]; then
  echo "未找到 Release 产物，跳过字符串检查（仅完成编译校验）。"
  exit 0
fi

for needle in "${forbidden[@]}"; do
  for file in "${targets[@]}"; do
    if strings "$file" 2>/dev/null | grep -qF -- "$needle"; then
      echo "FAIL: Release 产物 $file 含有 E2E 动作字符串：$needle"
      found=1
    fi
  done
done

if [ "$found" -ne 0 ]; then
  echo "Release 门禁失败：调试桥实现进入了生产构建。"
  exit 1
fi

echo "PASS: Release 构建不含 E2E 调试桥实现。"
