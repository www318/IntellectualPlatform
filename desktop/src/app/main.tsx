import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "../tokens.css";
import "../style.css";
import "../herdr.css";
import "../enterprise.css";
import "../first-session.css";
import "../change-review.css";
import "../context-workspace.css";
import "../admin-workspace.css";
import "../herdr-19-ipx-refresh.css";
import "./mount.css";

import App from "./App";
import { AuthProvider } from "./auth";
import { ConfirmProvider } from "./confirm";
import { ToastProvider } from "./ui";
import { applyTheme, watchSystemTheme } from "../theme";

// 首屏防闪白由 index.html 内联脚本完成，这里接管后续主题切换与系统外观监听。
applyTheme();
watchSystemTheme();

/**
 * 启动失败时把错误写到页面上。
 *
 * 白屏没有任何信息，排查只能靠 DevTools；这里至少让"哪一行炸了"可见。
 * 注意：只有 React 还没渲染出内容时才接管画面。界面已经渲染后再改 #root 的
 * 背景和内边距，会在整页四周露出一圈深色边（看起来像窗口黑边），还会抹掉
 * 正在显示的界面；这种情况只写控制台。
 */
function showFatal(message: string): void {
  const detail = String(message ?? "未知错误");
  console.error("界面启动失败", detail);
  // 等 React 完成本次提交再判断，首帧渲染期间抛错不应把已经画好的界面变成错误页。
  requestAnimationFrame(() => {
    const container = document.getElementById("root");
    if (!container || container.childElementCount > 0) return;
    container.setAttribute(
      "style",
      "display:block;min-height:100vh;box-sizing:border-box;padding:24px 28px;" +
        "background:#0e1015;color:#fca5a5;font:12px/1.65 ui-monospace,SFMono-Regular,Menlo,monospace;" +
        "white-space:pre-wrap;overflow:auto",
    );
    container.textContent = `界面启动失败\n\n${detail}\n\n按 Cmd+Option+I 打开开发者工具查看完整堆栈。`;
  });
}

window.addEventListener("error", (event) => {
  const detail = event.error instanceof Error ? event.error.stack : event.message;
  showFatal(String(detail ?? "未知错误"));
});
window.addEventListener("unhandledrejection", (event) => {
  const reason = event.reason as unknown;
  showFatal(String(reason instanceof Error ? reason.stack : reason));
});

const container = document.getElementById("root");
if (!container) throw new Error("Missing #root container");

try {
  createRoot(container).render(
    <StrictMode>
      <ToastProvider>
        <AuthProvider>
          <ConfirmProvider>
            <App />
          </ConfirmProvider>
        </AuthProvider>
      </ToastProvider>
    </StrictMode>,
  );
} catch (cause) {
  showFatal(cause instanceof Error ? (cause.stack ?? cause.message) : String(cause));
}
