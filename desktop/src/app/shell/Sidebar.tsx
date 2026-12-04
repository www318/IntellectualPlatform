import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { WORKSPACES, navItemFor, workspaceForView, type NavItem } from "../../modes";
import type { ViewName } from "../../router";
import { resolvedTheme, setThemeChoice, themeChoice, type ThemeChoice } from "../../theme";
import { client } from "../api";
import { useAuth } from "../auth";

const MAX_AVATAR_BYTES = 2 * 1024 * 1024;
const AVATAR_TYPES = ["image/png", "image/jpeg", "image/webp"];

function errorText(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/**
 * 图标栏：全局导航 + 工作区工具栏宿主 + 账号区。
 *
 * 它不再固定贴在标题栏，而是由 Shell 放进上/下/左/右四个停靠位中的一处。
 * 导航只渲染五个工作区入口；每个工作区内部的页面由右侧上下文面板、
 * 标签栏与 ⌘K 命令面板承载，避免图标栏重新变成 56 个图标的平铺列表。
 */
export function Sidebar({ current, onNavigate }: { current: ViewName; onNavigate(view: ViewName): void }) {
  const activeWorkspace = workspaceForView(current);
  const { user, logout, refresh } = useAuth();
  const initials = (user?.display_name || user?.email || "IP").slice(0, 2).toUpperCase();
  const avatarUrl = user?.avatar_url ?? null;
  const [profileOpen, setProfileOpen] = useState(false);
  const [theme, setTheme] = useState<ThemeChoice>(themeChoice);
  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [bio, setBio] = useState(user?.bio ?? "");
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [editing, setEditing] = useState(false);
  // 记录加载失败的地址；换新头像后旧地址不再生效，自动回退到首字母。
  const [brokenAvatar, setBrokenAvatar] = useState<string | null>(null);
  const profileRowRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // 用户开始编辑后，后台资料刷新不再覆盖输入框。
  const dirtyRef = useRef(false);
  const showAvatar = Boolean(avatarUrl) && brokenAvatar !== avatarUrl;
  // 第二段只列当前工作区的真实页面（首页 + 前几个非详情页）；不伪造「最近访问」
  // 或项目名——那些数据当前没有来源。
  const workspacePages: NavItem[] = activeWorkspace
    ? [navItemFor(activeWorkspace.home), ...activeWorkspace.sections
        .flatMap((section) => section.items.filter((item) => !item.detail))
        .filter((item) => item.view !== activeWorkspace.home)]
        .filter((item): item is NavItem => Boolean(item))
        .slice(0, 6)
    : [];

  useEffect(() => {
    const search = document.querySelector<HTMLButtonElement>("[data-command-search]");
    const open = () => window.dispatchEvent(new CustomEvent("ipx:open-command-palette"));
    search?.addEventListener("click", open);
    return () => search?.removeEventListener("click", open);
  }, []);

  useEffect(() => {
    if (dirtyRef.current) return;
    setDisplayName(user?.display_name ?? "");
    setBio(user?.bio ?? "");
  }, [user?.display_name, user?.bio]);

  // 账号菜单点击外部或按 Esc 关闭，行为与经典实现一致。
  useEffect(() => {
    if (!profileOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (profileRowRef.current?.contains(event.target as Node)) return;
      setProfileOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setProfileOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [profileOpen]);

  function chooseTheme(next: ThemeChoice) {
    setThemeChoice(next);
    setTheme(next);
  }

  function toggleProfile() {
    if (!profileOpen) {
      setNotice(null);
      setEditing(false);
      dirtyRef.current = false;
      // 头像地址是带时效的预签名链接，打开菜单时顺手刷新一次。
      void refresh().catch(() => undefined);
    }
    setProfileOpen((open) => !open);
  }

  function startEditing() {
    dirtyRef.current = false;
    setDisplayName(user?.display_name ?? "");
    setBio(user?.bio ?? "");
    setNotice(null);
    setEditing(true);
  }

  function cancelEditing() {
    dirtyRef.current = false;
    setDisplayName(user?.display_name ?? "");
    setBio(user?.bio ?? "");
    setNotice(null);
    setEditing(false);
  }

  async function saveProfile(event: FormEvent) {
    event.preventDefault();
    const name = displayName.trim();
    if (!name) {
      setNotice({ tone: "error", text: "显示名不能为空" });
      return;
    }
    setSaving(true);
    setNotice(null);
    try {
      await client.request("/auth/me", {
        method: "PATCH",
        body: { display_name: name, bio: bio.trim() },
      });
      await refresh().catch(() => undefined);
      dirtyRef.current = false;
      setNotice({ tone: "ok", text: "资料已保存" });
    } catch (cause) {
      setNotice({ tone: "error", text: errorText(cause) });
    } finally {
      setSaving(false);
    }
  }

  async function uploadAvatar(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!AVATAR_TYPES.includes(file.type)) {
      setNotice({ tone: "error", text: "头像仅支持 PNG、JPEG 或 WebP" });
      return;
    }
    if (file.size > MAX_AVATAR_BYTES) {
      setNotice({ tone: "error", text: "头像不能超过 2 MB" });
      return;
    }
    setUploading(true);
    setNotice(null);
    try {
      const form = new FormData();
      form.append("file", file);
      await client.request("/auth/me/avatar", { method: "POST", form });
      await refresh().catch(() => undefined);
      setBrokenAvatar(null);
      setNotice({ tone: "ok", text: "头像已更新" });
    } catch (cause) {
      setNotice({ tone: "error", text: errorText(cause) });
    } finally {
      setUploading(false);
    }
  }

  async function removeAvatar() {
    setUploading(true);
    setNotice(null);
    try {
      await client.request("/auth/me/avatar", { method: "DELETE" });
      await refresh().catch(() => undefined);
      setBrokenAvatar(null);
      setNotice({ tone: "ok", text: "已移除头像" });
    } catch (cause) {
      setNotice({ tone: "error", text: errorText(cause) });
    } finally {
      setUploading(false);
    }
  }

  function avatarNode(size: "sm" | "lg") {
    const className = size === "lg" ? "avatar avatar-lg" : "avatar";
    if (showAvatar && avatarUrl) {
      return (
        <span className={className}>
          <img src={avatarUrl} alt="" onError={() => setBrokenAvatar(avatarUrl)} />
        </span>
      );
    }
    return <span className={className}>{size === "lg" ? initials.slice(0, 1) : initials}</span>;
  }

  return (
    <aside className="sidebar" id="sidebar">
      <button className="brand sidebar-brand" type="button" onClick={() => onNavigate(activeWorkspace?.home ?? "agent-board")} aria-label="Pegasus Desktop 首页">
        <span className="brand-mark" aria-hidden="true">P</span>
        <span className="brand-text"><strong>Pegasus</strong><small>Desktop</small></span>
        <span className="sidebar-workspace-menu" aria-hidden="true">⌄</span>
      </button>

      <button className="sidebar-search" type="button" data-command-search aria-label="搜索页面与操作，Command K">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4"/></svg>
        <span>搜索页面与操作</span><kbd>⌘K</kbd>
      </button>

      <div className="sidebar-section-label">工作区</div>
      <div id="sidebar-nav" className="sidebar-nav">
        {WORKSPACES.map((workspace) => {
          const active = activeWorkspace?.id === workspace.id;
          return (
            <button
              key={workspace.id}
              className={`nav-item${active ? " active" : ""}`}
              type="button"
              data-view={workspace.home}
              data-workspace={workspace.id}
              title={`${workspace.label} · ${workspace.summary}`}
              aria-label={workspace.label}
              aria-current={active ? "page" : undefined}
              onClick={() => onNavigate(workspace.home)}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinejoin="round"
                dangerouslySetInnerHTML={{ __html: workspace.icon }}
              />
              <span>{workspace.short}</span>
              {active ? <span className="nav-chevron" aria-hidden="true">⌄</span> : null}
            </button>
          );
        })}
      </div>

      {workspacePages.length > 0 ? (
        <div className="sidebar-projects">
          <div className="sidebar-section-label">工作区页面</div>
          {workspacePages.map((item) => (
            <button
              key={item.view}
              className={`sidebar-project${current === item.view ? " active" : ""}`}
              type="button"
              onClick={() => onNavigate(item.view)}
              title={item.desc}
            >
              <span className="project-glyph" aria-hidden="true">{item.label.slice(0, 1)}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      ) : null}

      <div className="sidebar-foot">
        <div className="profile-row" ref={profileRowRef}>
          <button
            className="profile-trigger"
            type="button"
            data-profile-menu
            aria-haspopup="dialog"
            aria-expanded={profileOpen}
            title="账号菜单"
            onClick={toggleProfile}
          >
            <span id="profile-avatar">{avatarNode("sm")}</span>
            <span className="meta">
              <strong id="profile-name">{user?.display_name || "—"}</strong>
              <small id="profile-email">{user?.email || "—"}</small>
            </span>
          </button>
          <button className="icon-btn" type="button" title="退出登录" data-logout onClick={() => void logout()}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3" />
              <path d="M10 8l-4 4 4 4M6 12h9" />
            </svg>
          </button>

          <div className="profile-pop" id="profile-pop" role="dialog" aria-label="账号菜单" hidden={!profileOpen}>
            <div className="status-pop-head">
              <button
                className="profile-avatar-btn"
                type="button"
                title="更换头像"
                aria-label="更换头像"
                disabled={uploading}
                onClick={() => fileRef.current?.click()}
              >
                {avatarNode("lg")}
                <span className="profile-avatar-badge" aria-hidden="true">
                  <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                    <path d="M4 8h3l1.5-2h7L17 8h3v11H4z" />
                    <circle cx="12" cy="13" r="3.2" />
                  </svg>
                </span>
              </button>
              <input
                ref={fileRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                hidden
                onChange={(event) => void uploadAvatar(event)}
              />
              <span className="profile-pop-id">
                <strong>{user?.display_name || "—"}</strong>
                <small>{user?.email || "—"}</small>
              </span>
              {editing ? null : (
                <button
                  className="profile-edit-btn"
                  type="button"
                  title="编辑资料"
                  aria-label="编辑资料"
                  onClick={startEditing}
                >
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9">
                    <path d="M4 20h4l10-10-4-4L4 16v4Z" />
                    <path d="m13 7 4 4" />
                  </svg>
                </button>
              )}
              <button
                className="status-pop-close"
                type="button"
                title="关闭"
                onClick={() => setProfileOpen(false)}
              >
                ×
              </button>
            </div>

            {editing ? (
              <form className="profile-form" onSubmit={(event) => void saveProfile(event)}>
                <label className="profile-field">
                  <span>显示名</span>
                  <input
                    value={displayName}
                    maxLength={160}
                    placeholder="你的名字"
                    onChange={(event) => {
                      dirtyRef.current = true;
                      setDisplayName(event.target.value);
                    }}
                  />
                </label>
                <label className="profile-field">
                  <span>个人简介</span>
                  <textarea
                    value={bio}
                    maxLength={500}
                    rows={2}
                    placeholder="一句话介绍自己"
                    onChange={(event) => {
                      dirtyRef.current = true;
                      setBio(event.target.value);
                    }}
                  />
                </label>
                <div className="profile-form-row">
                  {avatarUrl ? (
                    <button
                      className="profile-text-btn danger"
                      type="button"
                      disabled={uploading}
                      onClick={() => void removeAvatar()}
                    >
                      {uploading ? "处理中…" : "移除头像"}
                    </button>
                  ) : (
                    <span className="profile-form-spacer" />
                  )}
                  <div className="profile-form-buttons">
                    <button className="profile-text-btn" type="button" onClick={cancelEditing}>
                      取消
                    </button>
                    <button
                      className="profile-save"
                      type="submit"
                      disabled={saving || uploading || !displayName.trim()}
                    >
                      {saving ? "保存中…" : "保存"}
                    </button>
                  </div>
                </div>
              </form>
            ) : (
              <div className="profile-theme">
                <div className="profile-theme-head">
                  <span className="profile-theme-label">外观</span>
                  <small>{theme === "system" ? `当前${resolvedTheme(theme) === "dark" ? "深色" : "浅色"}` : "手动选择"}</small>
                </div>
                <div className="profile-theme-seg" role="radiogroup" aria-label="外观主题">
                  <button
                    className="profile-theme-option"
                    type="button"
                    role="radio"
                    aria-checked={theme === "system"}
                    data-theme-choice="system"
                    onClick={() => chooseTheme("system")}
                  >
                    跟随系统
                  </button>
                  <button
                    className="profile-theme-option"
                    type="button"
                    role="radio"
                    aria-checked={theme === "light"}
                    data-theme-choice="light"
                    onClick={() => chooseTheme("light")}
                  >
                    浅色
                  </button>
                  <button
                    className="profile-theme-option"
                    type="button"
                    role="radio"
                    aria-checked={theme === "dark"}
                    data-theme-choice="dark"
                    onClick={() => chooseTheme("dark")}
                  >
                    深色
                  </button>
                </div>
              </div>
            )}
            {notice ? (
              <p className={`profile-hint ${notice.tone}`} role={notice.tone === "error" ? "alert" : undefined}>
                {notice.text}
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </aside>
  );
}
