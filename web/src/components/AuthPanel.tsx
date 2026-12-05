import { useState, type FormEvent } from "react";

import { api, session } from "../api";
import type { User } from "../types";
import { Icon } from "./Icon";
import { Button } from "./ui";

type Mode = "register" | "login";

interface Props {
  onAuthenticated: (user: User) => void;
}

export function AuthPanel({ onAuthenticated }: Props) {
  const [mode, setMode] = useState<Mode>("register");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [tenantSlug, setTenantSlug] = useState(session.tenantSlug());

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setPending(true);
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");
    const submittedSlug = String(form.get("tenant_slug") ?? "").trim();
    try {
      // Register creates the tenant and returns its slug; login needs that slug
      // as input, so it is remembered for the next visit either way.
      const result =
        mode === "register"
          ? await api.register({
              tenant_name: String(form.get("tenant_name") ?? "").trim(),
              name: String(form.get("name") ?? "").trim(),
              email,
              password,
            })
          : await api.login({ email, password, tenant_slug: submittedSlug });
      const slug = result.tenant_slug ?? submittedSlug;
      session.set(result.access_token, slug, result.refresh_token);
      if (slug) setTenantSlug(slug);
      onAuthenticated(await api.me());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "请求失败");
    } finally {
      setPending(false);
    }
  }

  function switchMode(next: Mode) {
    setMode(next);
    setError("");
  }

  return (
    <section id="auth-panel" className="auth-card">
      <div className="auth-copy">
        <span className="eyebrow">从这里开始</span>
        <h2>把团队资料，<br />变成可查证的答案。</h2>
        <p>每个企业都有独立的知识空间。上传资料后，可按权限检索并查看回答出处。</p>
        <ul className="auth-features">
          <li>
            <Icon name="database" size={16} /> 同时检索语义与关键词
          </li>
          <li>
            <Icon name="shield" size={16} /> 高风险操作需要审批
          </li>
          <li>
            <Icon name="file" size={16} /> 回答附原文与 PDF 页码
          </li>
        </ul>
        <div className="auth-mark">
          <img src={`${import.meta.env.BASE_URL}brand/ipx-symbol-white.svg`} alt="" />
        </div>
      </div>
      <form id="auth-form" onSubmit={submit}>
        <div className="tabs">
          <button type="button" className={`tab${mode === "register" ? " selected" : ""}`} onClick={() => switchMode("register")}>
            创建账户
          </button>
          <button type="button" className={`tab${mode === "login" ? " selected" : ""}`} onClick={() => switchMode("login")}>
            登录
          </button>
        </div>

        {mode === "register" ? (
          <>
            <label id="tenant-field">
              企业名称
              <input name="tenant_name" autoComplete="organization" placeholder="例如：Acme 科技" required minLength={2} />
            </label>
            <label id="name-field">
              你的姓名
              <input name="name" autoComplete="name" placeholder="例如：王家宝" required />
            </label>
          </>
        ) : (
          <label id="tenant-slug-field">
            企业标识
            <input name="tenant_slug" autoComplete="off" spellCheck={false} defaultValue={tenantSlug} placeholder="例如：acme-tech" required />
          </label>
        )}

        <label>
          工作邮箱
          <input name="email" type="email" inputMode="email" autoComplete="email" spellCheck={false} placeholder="例如：you@company.com" required />
        </label>
        <label>
          密码
          <input name="password" type="password" autoComplete={mode === "register" ? "new-password" : "current-password"} placeholder="至少 10 位" required minLength={10} />
        </label>

        <Button variant="primary" block type="submit" id="auth-submit" disabled={pending}>
          {pending ? "请稍候…" : mode === "register" ? "创建账户" : "登录"}
        </Button>
        <div id="auth-error" className="error" role="alert">
          {error}
        </div>
        <p className="auth-foot">
          {mode === "register" ? "已有账户？" : "还没有账户？"}
          <button
            type="button"
            className="link-button"
            onClick={() => switchMode(mode === "register" ? "login" : "register")}
          >
            {mode === "register" ? "直接登录" : "创建账户"}
          </button>
        </p>
      </form>
    </section>
  );
}
