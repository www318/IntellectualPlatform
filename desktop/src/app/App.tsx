import { useAuth } from "./auth";
import { LoginPage } from "./pages/LoginPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { renderView } from "./dispatch";
import { useNavigate, useRoute } from "./router";
import { Shell } from "./shell/Shell";

export default function App() {
  const { ready, user } = useAuth();
  const route = useRoute();
  const navigate = useNavigate();

  if (!ready) {
    return (
      <div className="login-screen">
        <p style={{ opacity: 0.6, fontSize: 13 }}>正在恢复会话…</p>
      </div>
    );
  }

  if (!user) return <LoginPage />;

  // 工作区常驻挂载：切到其他页面时只隐藏内容，portal 进图标栏的工具栏仍然可见，
  // 打开的文件、终端与对话状态也不会因为导航而丢失。
  const notFound = route.unknownPath;
  const workspaceActive = !notFound && route.view === "workspace";

  return (
    <Shell view={route.view} id={route.id} onNavigate={navigate}>
      <WorkspacePage hidden={!workspaceActive} />
      {notFound ? (
        <NotFoundPage path={notFound} />
      ) : workspaceActive ? null : (
        renderView(route.view, route.id)
      )}
    </Shell>
  );
}
