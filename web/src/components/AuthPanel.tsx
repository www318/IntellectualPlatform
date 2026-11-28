import { useState, type FormEvent } from "react";

import { api, session } from "../api";
import type { User } from "../types";
import { Icon } from "./Icon";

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
      session.set(result.access_token, slug);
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
        <span className="eyebrow">Get Started</span>
        <h2>建立你的<br />企业知识工作区</h2>
        <p>注册即创建独立租户，数据在同一套 Postgres 中按租户隔离。</p>
        <ul className="auth-features">
          <li>
            <Icon name="database" size={16} /> 混合检索：向量 + 关键词 + 重排
          </li>
          <li>
            <Icon name="shield" size={16} /> 高风险工具调用需第二位管理员审批
          </li>
          <li>
            <Icon name="file" size={16} /> 回答附原文片段与 PDF 页码
          </li>
        </ul>
        <div className="auth-mark">IPX</div>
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
              <input name="tenant_name" placeholder="例如：Acme 科技" required minLength={2} />
            </label>
            <label id="name-field">
              你的姓名
              <input name="name" placeholder="姓名" required />
            </label>
          </>
        ) : (
          <label id="tenant-slug-field">
            企业标识
            <input name="tenant_slug" defaultValue={tenantSlug} placeholder="注册完成后显示的企业标识" required />
          </label>
        )}

        <label>
          工作邮箱
          <input name="email" type="email" placeholder="you@company.com" required />
        </label>
        <label>
          密码
          <input name="password" type="password" placeholder="至少 10 位" required minLength={10} />
        </label>

        <button className="button primary full" type="submit" id="auth-submit" disabled={pending}>
          {pending ? "请稍候…" : mode === "register" ? "创建账户" : "登录"}
        </button>
        <div id="auth-error" className="error">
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
