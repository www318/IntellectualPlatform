import { usePhoneConsole } from "./usePhoneConsole";
import { PhoneHomeView } from "./PhoneHomeView";
import { PhoneRunView } from "./PhoneRunView";

/**
 * 手机远程控制台：设备状态、最近任务、运行时间线、工具审批与结果回复。
 * 所有数据来自真实接口；没有知识库或设备时给出可执行的空态，不伪造任务。
 *
 * 入口只保留启动/登录/无权限状态；数据与交互在 usePhoneConsole，
 * 首页与运行页分别由 PhoneHomeView / PhoneRunView 渲染。
 */
export function PhoneConsole() {
  const model = usePhoneConsole();
  const {
    booting,
    user,
    authMode,
    setAuthMode,
    submitLogin,
    authBusy,
    authError,
    forbidden,
    logout,
    screen,
  } = model;

  if (booting) {
    return (
      <main className="phone-shell">
        <div className="ph-boot">正在验证登录状态…</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="phone-shell">
        <header className="ph-head">
          <div className="ph-brand">
            <span className="ph-logo">IPX</span>
            <h1>远程</h1>
          </div>
        </header>
        <section className="ph-login-card">
          <div className="ph-login-title">
            <h2>连接到你的电脑</h2>
            <p>用管理员账号或一次性配对码登录，在手机上看任务、批准操作、读结果。</p>
          </div>
          <div className="ph-tabs login" role="tablist">
            <button
              type="button"
              className={authMode === "password" ? "on" : ""}
              onClick={() => setAuthMode("password")}
            >
              账号登录
            </button>
            <button
              type="button"
              className={authMode === "code" ? "on" : ""}
              onClick={() => setAuthMode("code")}
            >
              配对码
            </button>
          </div>
          <form className="ph-form" onSubmit={submitLogin}>
            {authMode === "password" ? (
              <>
                <label>
                  企业标识
                  <input name="tenant_slug" autoComplete="organization" spellCheck={false} placeholder="例如 ipx-demo-1a2b3c" required />
                </label>
                <label>
                  工作邮箱
                  <input name="email" type="email" inputMode="email" autoComplete="email" spellCheck={false} placeholder="you@company.com" required />
                </label>
                <label>
                  密码
                  <input name="password" type="password" autoComplete="current-password" placeholder="至少 10 位" required minLength={10} />
                </label>
              </>
            ) : (
              <label>
                配对码
                <input name="code" autoComplete="one-time-code" spellCheck={false} placeholder="粘贴电脑端显示的配对码" required />
              </label>
            )}
            <button className="ph-btn dark wide" type="submit" disabled={authBusy}>
              {authBusy ? "请稍候…" : authMode === "password" ? "登录" : "使用配对码登录"}
            </button>
            {authError && <p className="ph-note danger" role="alert">{authError}</p>}
            <p className="ph-hint">配对码短期有效且只能使用一次，不会留在浏览器地址栏里。</p>
          </form>
        </section>
      </main>
    );
  }

  if (forbidden) {
    return (
      <main className="phone-shell">
        <header className="ph-head">
          <div className="ph-brand">
            <span className="ph-logo">IPX</span>
            <h1>远程</h1>
          </div>
          <button className="ph-icon-btn" type="button" onClick={logout}>退出</button>
        </header>
        <section className="ph-login-card">
          <h2>仅管理员可用</h2>
          <p>手机远程控制台与“本地设备”管理权限一致，需要租户管理员角色。</p>
        </section>
      </main>
    );
  }

  if (screen === "run") return <PhoneRunView model={model} />;
  return <PhoneHomeView model={model} />;
}
