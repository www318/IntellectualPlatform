import { useAuth } from "./auth";
import { LoginPage } from "./pages/LoginPage";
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

  return (
    <Shell view={route.view} onNavigate={(view) => navigate(view)}>
      {renderView(route.view, route.id)}
    </Shell>
  );
}
