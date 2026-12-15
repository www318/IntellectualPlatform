import { useState, type FormEvent } from "react";

import { API_ORIGIN, readTenantSlug } from "../api";
import { useAuth } from "../auth";

export function LoginPage() {
  const { login, error, offlineSession, reconnect } = useAuth();
  const [slug, setSlug] = useState(readTenantSlug);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (!slug.trim()) {
      setLocalError("请输入租户标识");
      return;
    }
    setShowPassword(false);
    setBusy(true);
    setLocalError(null);
    try {
      await login(slug.trim(), email.trim(), password);
    } catch {
      // 错误文本由 AuthProvider 归一化后通过 error 暴露。
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <form className="login-card" onSubmit={onSubmit} autoComplete="on">
        <div className="brand">
          <img src="/horse-logo.png" width="36" height="36" alt="" />
          <div className="brand-text">
            <strong>IPX</strong>
            <small>Enterprise AI Workspace</small>
          </div>
        </div>

        <h1>登录工作空间</h1>
        <p className="login-hint">使用 IPX Web 账号登录，登录凭证仅保存在本机。</p>

        <label className="field">
          <span>租户标识</span>
          <input
            required
            spellCheck={false}
            placeholder="acme"
            autoCapitalize="none"
            autoComplete="organization"
            value={slug}
            onChange={(event) => { setLocalError(null); setSlug(event.target.value); }}
          />
        </label>
        <label className="field">
          <span>邮箱</span>
          <input
            type="email"
            autoComplete="username"
            required
            spellCheck={false}
            placeholder="you@company.com"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </label>
        <div className="field login-password">
          <label htmlFor="login-password">密码</label>
          <input
            id="login-password"
            autoComplete="current-password"
            type={showPassword ? "text" : "password"}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <button type="button" disabled={busy} onClick={() => setShowPassword(!showPassword)}
            aria-label={showPassword ? "隐藏密码" : "显示密码"}>
            {showPassword ? "隐藏" : "显示"}
          </button>
        </div>

        {(localError ?? error) && (
          <p className="login-error" role="alert">
            {localError ?? error}
          </p>
        )}
        {offlineSession && (
          <button type="button" className="btn wide" disabled={busy} onClick={() => void reconnect()}>
            重新连接原会话
          </button>
        )}
        <button className="btn primary wide" type="submit" disabled={busy}>
          {busy ? "登录中…" : "登录"}
        </button>
        <small className="login-foot">
          服务地址 <code>{API_ORIGIN}</code>
        </small>
      </form>
    </div>
  );
}
