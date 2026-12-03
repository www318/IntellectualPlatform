import { useState, type FormEvent } from "react";

import { API_ORIGIN } from "../api";
import { useAuth } from "../auth";

const LAST_SLUG = "ipx.desktop.tenant_slug";

export function LoginPage() {
  const { login, error } = useAuth();
  const [slug, setSlug] = useState(() => localStorage.getItem(LAST_SLUG) ?? "");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setLocalError(null);
    try {
      await login(slug.trim(), email.trim(), password);
      localStorage.setItem(LAST_SLUG, slug.trim());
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
          <span className="brand-mark" aria-hidden="true">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
              <path d="M5 4h3v16H5z" fill="#fff" />
              <circle cx="15.5" cy="8" r="3" fill="#fff" opacity=".9" />
              <path d="M12 14c2.2 0 4 1.6 4 4h-3.2c0-1-.4-1.6-1.3-1.6-1 0-1.5.6-1.5 1.6H7c0-2.4 2-4 5-4Z" fill="#fff" opacity=".65" />
            </svg>
          </span>
          <div className="brand-text">
            <strong>Pegasus</strong>
            <small>Desktop</small>
          </div>
        </div>

        <h1>登录工作空间</h1>
        <p className="login-hint">使用与 IPX Web 相同的租户标识、邮箱和密码。令牌只保存在本机。</p>

        <label className="field">
          <span>租户标识</span>
          <input
            required
            spellCheck={false}
            placeholder="acme"
            value={slug}
            onChange={(event) => setSlug(event.target.value)}
          />
        </label>
        <label className="field">
          <span>邮箱</span>
          <input
            type="email"
            required
            spellCheck={false}
            placeholder="you@company.com"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </label>
        <label className="field">
          <span>密码</span>
          <input
            type="password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>

        {(localError ?? error) && (
          <p className="login-error" role="alert">
            {localError ?? error}
          </p>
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
