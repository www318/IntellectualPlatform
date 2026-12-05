import { useCallback, useEffect, useState, type ReactNode } from "react";

import type { ModelProfile, ModelProvider } from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import { goBack } from "../router";
import { EmptyState } from "../ui";

function Spark() {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
      <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
    </svg>
  );
}

function AdminHead({ title, desc, actions }: { title: string; desc: string; actions: ReactNode }) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">
            <Spark />
          </span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope">
            <i />
            租户级
          </span>
        </div>
        <p>{desc}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" onClick={() => goBack("more")}>
          ← 返回
        </button>
        {actions}
      </div>
    </div>
  );
}

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">
        <Spark />
      </span>
      <div className="admin-insight-copy">
        <strong>{label}</strong>
        <span>{text}</span>
      </div>
    </div>
  );
}

function AdminStats({
  cells,
}: {
  cells: { label: string; value: string | number; tone?: "danger" | "ok" }[];
}) {
  const hasValue = cells.some((cell) => {
    const numeric =
      typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminPanel({
  title,
  more,
  children,
}: {
  title: string;
  more?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

const KINDS = ["openai-compatible", "anthropic", "custom"];

/**
 * 模型服务（供应商 + Profile）。
 *
 * 提交逻辑逐字段照搬经典实现（含默认值 kind=openai-compatible、
 * params={}、enabled 勾选），避免两套行为分叉。
 */
export function ModelsPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const [providers, setProviders] = useState<ModelProvider[]>([]);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [providerFormOpen, setProviderFormOpen] = useState(false);
  const [profileFormOpen, setProfileFormOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ModelProvider | null>(null);
  const [editingProfile, setEditingProfile] = useState<ModelProfile | null>(null);
  const [profileProviderId, setProfileProviderId] = useState("");

  const canManage = (user?.roles ?? []).includes("admin");

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const [providerList, profileList] = await Promise.all([
        client.request<ModelProvider[]>("/model-providers"),
        client.request<ModelProfile[]>("/model-profiles"),
      ]);
      if (!alive()) return;
      setProviders(providerList);
      setProfiles(profileList);
      setError(null);
    } catch (cause) {
      if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  async function remove(path: string, id: string, label: string) {
    if (busy) return;
    setBusy(id);
    try {
      await client.request(path, { method: "DELETE" });
      toast(`${label}已删除`, "ok");
      await load();
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function removeProvider(provider: ModelProvider, profileCount: number) {
    if (busy) return;
    const ok = await confirm({
      title: "删除模型供应商",
      body:
        profileCount > 0 ? (
          <>
            删除「{provider.name}」将同时删除其下 {profileCount} 个 Model Profile，绑定这些
            Profile 的 Harness 会失去可用模型。此操作无法撤销。
          </>
        ) : (
          <>
            删除「{provider.name}」不会影响任何 Profile，但此操作无法撤销。
          </>
        ),
      confirmLabel: "删除供应商",
      tone: "danger",
    });
    if (!ok) return;
    await remove(`/model-providers/${encodeURIComponent(provider.id)}`, provider.id, "供应商");
  }

  async function submit(kind: string, form: HTMLFormElement) {
    const data = new FormData(form);
    const text = (key: string) => String(data.get(key) ?? "").trim();

    try {
      if (kind === "model-provider-create") {
        const name = text("name");
        if (!name) {
          toast("请填写供应商名称", "warn");
          return;
        }
        await client.request("/model-providers", {
          method: "POST",
          body: {
            name,
            kind: text("kind") || "openai-compatible",
            base_url: text("base_url"),
            auth_ref: text("auth_ref"),
          },
        });
        toast("模型供应商已添加", "ok");
        setProviderFormOpen(false);
        await load();
        return;
      }

      if (kind === "model-provider-update") {
        const providerId = text("provider_id");
        if (!providerId) return;
        await client.request(`/model-providers/${encodeURIComponent(providerId)}`, {
          method: "PATCH",
          body: {
            name: text("name"),
            kind: text("kind") || "custom",
            base_url: text("base_url"),
            auth_ref: text("auth_ref"),
            status: text("status") || "active",
          },
        });
        setEditingProvider(null);
        toast("供应商已更新", "ok");
        await load();
        return;
      }

      if (kind === "model-profile-create") {
        const name = text("name");
        const model = text("model");
        const providerId = text("provider_id");
        if (!name || !model) {
          toast("请填写 Profile 名称与模型", "warn");
          return;
        }
        if (!providerId) {
          toast("先选择供应商", "warn");
          return;
        }
        await client.request(`/model-providers/${encodeURIComponent(providerId)}/profiles`, {
          method: "POST",
          body: {
            name,
            model,
            params: {},
            context_window: Number(data.get("context_window") ?? 0) || 0,
          },
        });
        toast("Model Profile 已添加", "ok");
        setProfileFormOpen(false);
        await load();
        return;
      }

      if (kind === "model-profile-update") {
        const profileId = text("profile_id");
        if (!profileId) return;
        const name = text("name");
        const model = text("model");
        if (!name || !model) {
          toast("请填写 Profile 名称与模型", "warn");
          return;
        }
        await client.request(`/model-profiles/${encodeURIComponent(profileId)}`, {
          method: "PATCH",
          body: {
            name,
            model,
            context_window: Number(data.get("context_window") ?? 0) || 0,
            enabled: data.get("enabled") === "on",
          },
        });
        setEditingProfile(null);
        toast("Model Profile 已更新", "ok");
        await load();
      }
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    }
  }

  function openProviderEdit(provider: ModelProvider) {
    setEditingProvider(provider);
    setProviderFormOpen(true);
  }

  function openProfileCreate(providerId: string) {
    setEditingProfile(null);
    setProfileProviderId(providerId);
    setProfileFormOpen(true);
  }

  function openProfileEdit(profile: ModelProfile) {
    setEditingProfile(profile);
    setProfileProviderId(profile.provider_id ?? "");
    setProfileFormOpen(true);
  }

  function providerCard(provider: ModelProvider) {
    const own = profiles.filter((profile) => profile.provider_id === provider.id);
    return (
      <div className="model-provider-card" key={provider.id}>
        <div className="admin-row">
          <div className="admin-row-main">
            <div className="task-name">
              {provider.name}{" "}
              <span className={`chip${provider.status === "active" ? " ok" : ""}`}>
                {provider.status === "active" ? "启用" : "停用"}
              </span>
            </div>
            <div className="task-sub mono">
              {provider.kind} · {provider.base_url || "SDK 默认地址"}
            </div>
            <div className="admin-meta">
              <span className={`chip${provider.auth_ref ? " ok" : " warn"}`}>
                {provider.auth_ref ? `凭证 ${provider.auth_ref}` : "未配置凭证"}
              </span>
              <span className="chip">{own.length} 个 Profile</span>
              <span className="chip">更新 {fmtTime(provider.updated_at)}</span>
            </div>
          </div>
          {canManage ? (
            <div className="admin-row-actions">
              <button className="btn sm" type="button" onClick={() => openProviderEdit(provider)}>
                编辑
              </button>
              <button className="btn sm" type="button" onClick={() => openProfileCreate(provider.id)}>
                ＋ Profile
              </button>
              <button
                className="btn sm danger"
                type="button"
                disabled={busy === provider.id}
                onClick={() => void removeProvider(provider, own.length)}
              >
                删除
              </button>
            </div>
          ) : null}
        </div>
        {own.length > 0 ? (
          <div className="model-profile-list">
            {own.map((profile) => (
              <div className="model-profile-row" key={profile.id}>
                <span className="mono">{profile.name}</span>
                <span className="mono muted">{profile.model}</span>
                <span className={`chip${profile.enabled ? " ok" : ""}`}>
                  {profile.enabled ? "启用" : "停用"}
                </span>
                <span className="muted">
                  {profile.context_window ? `${profile.context_window.toLocaleString()} ctx` : "—"}
                </span>
                {canManage ? (
                  <span className="model-profile-actions">
                    <button className="link-btn" type="button" onClick={() => openProfileEdit(profile)}>
                      编辑
                    </button>
                    <button
                      className="link-btn danger"
                      type="button"
                      onClick={() =>
                        void remove(`/model-profiles/${encodeURIComponent(profile.id)}`, profile.id, "Profile")
                      }
                    >
                      删除
                    </button>
                  </span>
                ) : null}
              </div>
            ))}
          </div>
        ) : (
          <div className="model-provider-empty">还没有 Profile；Harness 只能绑定这里登记的模型。</div>
        )}
      </div>
    );
  }

  function createProviderForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>添加模型供应商</h2>
          <button
            className="more"
            type="button"
            onClick={() => {
              setEditingProvider(null);
              setProviderFormOpen(false);
            }}
          >
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("model-provider-create", event.currentTarget);
          }}
        >
          <label>
            名称
            <input name="name" required maxLength={120} placeholder="例如 OpenAI" />
          </label>
          <label>
            协议
            <select name="kind">
              <option value="openai-compatible">openai-compatible</option>
              <option value="anthropic">anthropic</option>
              <option value="custom">custom</option>
            </select>
          </label>
          <label className="span-2">
            Base URL
            <input
              name="base_url"
              maxLength={1024}
              placeholder="https://api.example.com/v1（可留空）"
            />
          </label>
          <label className="span-2">
            凭证引用
            <input
              name="auth_ref"
              maxLength={200}
              pattern="[A-Z][A-Z0-9_]{2,80}"
              placeholder="OPENAI_API_KEY（环境变量名，不是密钥）"
              title="必须以大写字母开头，只包含大写字母、数字和下划线"
            />
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => {
                setEditingProvider(null);
                setProviderFormOpen(false);
              }}
            >
              取消
            </button>
            <button className="btn primary" type="submit">
              保存供应商
            </button>
          </div>
          <p className="admin-hint">
            只保存凭证引用名；真实密钥放在部署环境的 Secret 中，不会写入数据库。
          </p>
        </form>
      </section>
    );
  }

  function editProviderForm(provider: ModelProvider) {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>编辑供应商 · {provider.name}</h2>
          <button
            className="more"
            type="button"
            onClick={() => {
              setEditingProvider(null);
              setProviderFormOpen(false);
            }}
          >
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("model-provider-update", event.currentTarget);
          }}
        >
          <input type="hidden" name="provider_id" defaultValue={provider.id} />
          <label>
            名称
            <input name="name" required maxLength={120} defaultValue={provider.name} />
          </label>
          <label>
            协议
            <select name="kind" defaultValue={provider.kind}>
              {KINDS.map((kind) => (
                <option key={kind} value={kind}>
                  {kind}
                </option>
              ))}
            </select>
          </label>
          <label className="span-2">
            Base URL
            <input name="base_url" maxLength={1024} defaultValue={provider.base_url} />
          </label>
          <label className="span-2">
            凭证引用
            <input
              name="auth_ref"
              maxLength={200}
              pattern="[A-Z][A-Z0-9_]{2,80}"
              defaultValue={provider.auth_ref}
              placeholder="OPENAI_API_KEY"
              title="必须以大写字母开头，只包含大写字母、数字和下划线"
            />
          </label>
          <label>
            状态
            <select name="status" defaultValue={provider.status}>
              <option value="active">启用</option>
              <option value="disabled">停用</option>
            </select>
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => {
                setEditingProvider(null);
                setProviderFormOpen(false);
              }}
            >
              取消
            </button>
            <button className="btn primary" type="submit">
              保存修改
            </button>
          </div>
        </form>
      </section>
    );
  }

  function createProfileForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>添加 Model Profile</h2>
          <button
            className="more"
            type="button"
            onClick={() => {
              setEditingProfile(null);
              setProfileFormOpen(false);
            }}
          >
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("model-profile-create", event.currentTarget);
          }}
        >
          <label>
            供应商
            <select name="provider_id" required defaultValue={profileProviderId}>
              {providers.map((provider) => (
                <option key={provider.id} value={provider.id}>
                  {provider.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            名称
            <input name="name" required maxLength={120} placeholder="例如 default" />
          </label>
          <label>
            模型 ID
            <input name="model" required maxLength={160} placeholder="例如 deepseek-flash" />
          </label>
          <label>
            上下文窗口
            <input name="context_window" type="number" min="0" defaultValue={0} />
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => {
                setEditingProfile(null);
                setProfileFormOpen(false);
              }}
            >
              取消
            </button>
            <button className="btn primary" type="submit" disabled={providers.length === 0}>
              保存 Profile
            </button>
          </div>
          <p className="admin-hint">
            先有供应商再创建 Profile；Harness 绑定 Profile 后，Agent 版本才能固定具体模型。
          </p>
          <p className="admin-hint">
            模型 ID 填供应商 API 的标识（如 deepseek-flash），不是界面上的展示名。
          </p>
        </form>
      </section>
    );
  }

  function editProfileForm(profile: ModelProfile) {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>编辑 Profile · {profile.name}</h2>
          <button
            className="more"
            type="button"
            onClick={() => {
              setEditingProfile(null);
              setProfileFormOpen(false);
            }}
          >
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("model-profile-update", event.currentTarget);
          }}
        >
          <input type="hidden" name="profile_id" defaultValue={profile.id} />
          <label>
            名称
            <input name="name" required maxLength={120} defaultValue={profile.name} />
          </label>
          <label>
            模型 ID
            <input name="model" required maxLength={160} defaultValue={profile.model} />
          </label>
          <label>
            上下文窗口
            <input name="context_window" type="number" min="0" defaultValue={profile.context_window} />
          </label>
          <label className="admin-check span-2">
            <input type="checkbox" name="enabled" defaultChecked={profile.enabled} /> 启用该 Profile
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => {
                setEditingProfile(null);
                setProfileFormOpen(false);
              }}
            >
              取消
            </button>
            <button className="btn primary" type="submit">
              保存修改
            </button>
          </div>
          <p className="admin-hint">
            模型 ID 填供应商 API 的标识（如 deepseek-flash），不是界面上的展示名。
          </p>
        </form>
      </section>
    );
  }

  const active = providers.filter((provider) => provider.status === "active").length;
  const enabledProfiles = profiles.filter((profile) => profile.enabled).length;

  return (
    <section className="view active" data-panel="models">
      <AdminHead
        title="模型服务"
        desc="管理模型供应商与 Model Profile；Harness 与 Agent 版本只引用 Profile，不直接持有密钥。"
        actions={
          <>
            {canManage ? (
              <button
                className="btn"
                type="button"
                onClick={() => {
                  setEditingProvider(null);
                  setProviderFormOpen(true);
                }}
              >
                添加供应商
              </button>
            ) : null}
            {canManage ? (
              <button
                className="btn"
                type="button"
                disabled={providers.length === 0}
                onClick={() => {
                  setEditingProfile(null);
                  setProfileProviderId(providers[0]?.id ?? "");
                  setProfileFormOpen(true);
                }}
              >
                添加 Profile
              </button>
            ) : null}
            <button className="btn" type="button" onClick={() => void load()}>
              刷新
            </button>
          </>
        }
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}
      {!canManage ? <AdminInsight text="你是普通成员：可以查看模型配置，写操作仅限租户管理员。" /> : null}

      <AdminStats
        cells={[
          { label: "供应商", value: providers.length },
          { label: "启用", value: active, tone: "ok" },
          { label: "Model Profile", value: profiles.length },
          { label: "可用 Profile", value: enabledProfiles },
        ]}
      />

      {editingProvider
        ? editProviderForm(editingProvider)
        : providerFormOpen
          ? createProviderForm()
          : null}
      {editingProfile
        ? editProfileForm(editingProfile)
        : profileFormOpen
          ? createProfileForm()
          : null}

      <AdminPanel title="模型供应商" more={`${providers.length} 个`}>
        {loading && providers.length === 0 ? (
          <div className="panel-body muted-box">正在读取模型供应商…</div>
        ) : providers.length === 0 ? (
          <EmptyState
            title="还没有模型供应商"
            description={canManage ? "先添加一个 OpenAI 兼容或自定义供应商" : "等待管理员配置"}
          />
        ) : (
          <div className="panel-body model-provider-list">
            {providers.map((provider) => providerCard(provider))}
          </div>
        )}
      </AdminPanel>

      <p className="table-foot">
        删除供应商会级联删除其 Profile；Harness 绑定的默认 Profile 会被自动置空。
      </p>
    </section>
  );
}
