import { useEffect, useRef, useState } from "react";

import { useAuth } from "./auth";
import { LoginPage } from "./pages/LoginPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { renderView } from "./dispatch";
import { RecoveryResume } from "./RecoveryResume";
import {
  dismissRecovery,
  readDismissedRecoveryIds,
  readRecoveryEntries,
  RECOVERY_CHANGED_EVENT,
  type RecoveryEntry,
  type RecoveryScope,
} from "./recovery";
import { useNavigate, useRoute } from "./router";
import { Shell } from "./shell/Shell";

export default function App() {
  const { ready, user } = useAuth();
  const route = useRoute();
  const navigate = useNavigate();
  const scope: RecoveryScope | null = user ? { tenant_id: user.tenant_id, user_id: user.id } : null;
  const scopeKey = scope ? `${scope.tenant_id}:${scope.user_id}` : "";
  const [recoveryEntries, setRecoveryEntries] = useState<RecoveryEntry[]>([]);
  const [recoveryOpen, setRecoveryOpen] = useState(false);
  const autoCheckedScopes = useRef(new Set<string>());

  useEffect(() => {
    if (!scope) {
      setRecoveryEntries([]);
      setRecoveryOpen(false);
      return;
    }
    const load = () => {
      const dismissed = new Set(readDismissedRecoveryIds(window.sessionStorage, scope));
      const entries = readRecoveryEntries(window.localStorage, scope).filter(
        (entry) => !dismissed.has(entry.run_id),
      );
      setRecoveryEntries(entries);
      // 只在本次应用会话第一次看到该账号时主动打开；在页面中刚产生的新记录
      // 只进入标题栏入口，不打断用户当前操作。
      if (!autoCheckedScopes.current.has(scopeKey)) {
        autoCheckedScopes.current.add(scopeKey);
        if (entries.length > 0) setRecoveryOpen(true);
      }
    };
    load();
    window.addEventListener(RECOVERY_CHANGED_EVENT, load);
    window.addEventListener("storage", load);
    return () => {
      window.removeEventListener(RECOVERY_CHANGED_EVENT, load);
      window.removeEventListener("storage", load);
    };
  }, [scopeKey]);

  if (!ready) {
    return (
      <div className="login-screen">
        <p style={{ opacity: 0.6, fontSize: 13 }}>正在恢复会话…</p>
      </div>
    );
  }

  if (!user) return <LoginPage />;

  function dismissRecoveryPrompt() {
    if (!scope) return;
    dismissRecovery(
      window.sessionStorage,
      scope,
      recoveryEntries.map((entry) => entry.run_id),
    );
    setRecoveryEntries([]);
    setRecoveryOpen(false);
  }

  // 工作区常驻挂载：切到其他页面时只隐藏内容，portal 进图标栏的工具栏仍然可见，
  // 打开的文件、终端与对话状态也不会因为导航而丢失。
  const notFound = route.unknownPath;
  const workspaceActive = !notFound && route.view === "workspace";

  return (
    <>
      <Shell
        view={route.view}
        id={route.id}
        onNavigate={navigate}
        recoveryCount={recoveryEntries.length}
        onOpenRecovery={() => setRecoveryOpen(true)}
      >
        <WorkspacePage hidden={!workspaceActive} />
        {notFound ? (
          <NotFoundPage path={notFound} />
        ) : workspaceActive ? null : (
          renderView(route.view, route.id)
        )}
      </Shell>
      {scope ? (
        <RecoveryResume
          open={recoveryOpen}
          entries={recoveryEntries}
          onClose={() => setRecoveryOpen(false)}
          onDismiss={dismissRecoveryPrompt}
          onOpenRun={(runId) => {
            setRecoveryOpen(false);
            navigate("teams", runId);
          }}
        />
      ) : null}
    </>
  );
}
