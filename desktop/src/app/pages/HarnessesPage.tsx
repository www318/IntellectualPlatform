import { useCallback, useEffect, useState, type ReactNode } from "react";

import type { Harness, ModelProfile, ModelProvider } from "../../types";
import { toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";

const CAPABILITY_LABEL: Record<string, string> = {
  streaming: "流式",
  tools: "工具",
  checkpoint: "检查点",
  resume: "恢复",
  approval: "审批",
  sandbox: "沙箱",
};

const CAPABILITIES = ["streaming", "tools", "checkpoint", "resume", "approval", "sandbox"];

function capabilityChip(value: string) {
  return (
    <span className="chip" key={value}>
      {CAPABILITY_LABEL[value] ?? value}
    </span>
  );
}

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

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.7}
        >
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

/**
 * Harness 中心。
 *
 * 四个表单（新建 Harness、写配置、加供应商、加 Profile）与列表标记都由
 * 经典渲染器产出；React 只负责编辑态、JSON 解析与请求。
 * JSON 解析失败时保留文本并提示，和经典界面一致，不静默丢弃用户输入。
 */
export function HarnessesPage() {
  const [harnesses, setHarnesses] = useState<Harness[]>([]);
  const [providers, setProviders] = useState<ModelProvider[]>([]);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [providerFormOpen, setProviderFormOpen] = useState(false);
  const [profileFormOpen, setProfileFormOpen] = useState(false);
  const [editingConfigId, setEditingConfigId] = useState<string | null>(null);
  const [configDraft, setConfigDraft] = useState("");
  const [configSaving, setConfigSaving] = useState(false);

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const [harnessList, providerList, profileList] = await Promise.all([
        client.request<Harness[]>("/harnesses"),
        client.request<ModelProvider[]>("/model-providers"),
        client.request<ModelProfile[]>("/model-profiles"),
      ]);
      if (!alive()) return;
      setHarnesses(harnessList);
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

  function parseJson(text: string): Record<string, unknown> | null | "invalid" {
    if (!text.trim()) return null;
    try {
      const value: unknown = JSON.parse(text);
      if (value && typeof value === "object" && !Array.isArray(value)) {
        return value as Record<string, unknown>;
      }
      return "invalid";
    } catch {
      return "invalid";
    }
  }

  async function toggleHarness(harness: Harness) {
    if (busy) return;
    setBusy(harness.id);
    try {
      await client.request(`/harnesses/${encodeURIComponent(harness.id)}`, {
        method: "PATCH",
        body: { enabled: !harness.enabled },
      });
      await load();
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function submit(kind: string, form: HTMLFormElement, harnessId?: string) {
    const data = new FormData(form);
    const text = (key: string) => String(data.get(key) ?? "").trim();

    try {
      if (kind === "harness-config-update") {
        const targetHarnessId = harnessId || text("harness_id");
        if (!targetHarnessId) return;
        const config = parseJson(text("config"));
        if (config === "invalid") {
          toast("配置必须是 JSON 对象", "warn");
          return;
        }
        setConfigSaving(true);
        await client.request(`/harnesses/${encodeURIComponent(targetHarnessId)}`, {
          method: "PATCH",
          body: { config: config ?? {} },
        });
        setEditingConfigId(null);
        setConfigDraft("");
        toast("执行配置已保存", "ok");
        await load();
        return;
      }

      if (kind === "harness-create") {
        const name = text("name");
        if (!name) {
          toast("请填写 Harness 名称", "warn");
          return;
        }
        const config = parseJson(text("config"));
        if (config === "invalid") {
          toast("配置必须是 JSON 对象", "warn");
          return;
        }
        await client.request("/harnesses", {
          method: "POST",
          body: {
            name,
            kind: text("kind") || "native",
            version: text("version") || "1",
            description: text("description"),
            default_model_profile_id: text("default_model_profile_id") || null,
            capabilities: data.getAll("capability").map(String),
            config: config ?? {},
          },
        });
        setFormOpen(false);
        toast("Harness 已登记", "ok");
        await load();
        return;
      }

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
        setProviderFormOpen(false);
        toast("模型供应商已添加", "ok");
        await load();
        return;
      }

      if (kind === "model-profile-create") {
        const name = text("name");
        const model = text("model");
        const providerId = text("provider_id");
        if (!name || !model || !providerId) {
          toast("请填写 Profile 名称、模型与供应商", "warn");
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
        setProfileFormOpen(false);
        toast("Model Profile 已添加", "ok");
        await load();
      }
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setConfigSaving(false);
    }
  }

  function harnessRow(harness: Harness) {
    const config = harness.config ?? {};
    const protocol =
      typeof config.protocol === "string"
        ? config.protocol
        : harness.kind === "native"
          ? "native"
          : "ipx-jsonl";
    const command = Array.isArray(config.command) ? config.command.map(String).join(" ") : "";
    return (
      <div className="admin-block" key={harness.id}>
        <div className="admin-row">
          <div className="admin-row-main">
            <div className="task-name">
              {harness.name} <span className="admin-version">v{harness.version}</span>
            </div>
            <div className="task-sub">{harness.description || "没有描述"}</div>
            <div className="admin-meta">
              <span className="chip">{harness.kind}</span>
              <span className={`chip${harness.enabled ? " ok" : ""}`}>
                {harness.enabled ? "已启用" : "已停用"}
              </span>
              <span className="chip">{protocol}</span>
              {command ? (
                <span className="chip" title={command}>
                  {command.length > 48 ? `${command.slice(0, 48)}…` : command}
                </span>
              ) : null}
              {harness.default_model_profile_name ? (
                <span className="chip">模型 {harness.default_model_profile_name}</span>
              ) : (
                <span className="chip warn">未绑定模型</span>
              )}
              {harness.capabilities.map(capabilityChip)}
            </div>
          </div>
          <div className="admin-row-actions">
            {harness.kind === "native" ? null : (
              <button
                className="btn sm"
                type="button"
                disabled={busy === harness.id}
                onClick={() => {
                  setEditingConfigId(harness.id);
                  setConfigDraft(JSON.stringify(harness.config ?? {}, null, 2));
                }}
              >
                配置
              </button>
            )}
            <button
              className="btn sm"
              type="button"
              disabled={busy === harness.id}
              onClick={() => void toggleHarness(harness)}
            >
              {harness.enabled ? "停用" : "启用"}
            </button>
          </div>
        </div>
        {editingConfigId === harness.id ? (
          <form
            className="admin-form harness-config-editor"
            onSubmit={(event) => {
              event.preventDefault();
              void submit("harness-config-update", event.currentTarget, harness.id);
            }}
          >
            <label className="span-2">
              运行配置（JSON）
              <textarea
                name="config"
                rows={5}
                spellCheck={false}
                value={configDraft}
                onChange={(event) => setConfigDraft(event.target.value)}
              />
            </label>
            <div className="admin-form-actions">
              <button
                className="btn"
                type="button"
                onClick={() => {
                  setEditingConfigId(null);
                  setConfigDraft("");
                }}
              >
                取消
              </button>
              <button className="btn primary" type="submit" disabled={configSaving}>
                {configSaving ? "保存中…" : "保存配置"}
              </button>
            </div>
            <p className="admin-hint">保存后立即影响新启动的 Run；已运行中的 Run 不会改变。</p>
          </form>
        ) : null}
      </div>
    );
  }

  function harnessForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>新建 Harness</h2>
          <button className="more" type="button" onClick={() => setFormOpen((open) => !open)}>
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("harness-create", event.currentTarget);
          }}
        >
          <label>
            名称
            <input name="name" required maxLength={120} placeholder="例如 Native Loop" />
          </label>
          <label>
            类型
            <select name="kind">
              <option value="native">native · 内置执行循环</option>
              <option value="openhands">openhands</option>
              <option value="codex">codex</option>
              <option value="custom">custom</option>
            </select>
          </label>
          <label>
            版本
            <input name="version" required maxLength={32} defaultValue="1" />
          </label>
          <label>
            默认模型 Profile
            <select name="default_model_profile_id">
              <option value="">暂不绑定</option>
              {profiles
                .filter((profile) => profile.enabled)
                .map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name} · {profile.model}
                  </option>
                ))}
            </select>
          </label>
          <label className="span-2">
            描述
            <input name="description" maxLength={1000} placeholder="这个 Harness 适合什么任务" />
          </label>
          <label className="span-2">
            运行配置（JSON，仅外部 Harness 必填）
            <textarea
              name="config"
              rows={4}
              spellCheck={false}
              placeholder='{"command": ["python3", "/path/to/harness.py"], "protocol": "ipx-jsonl", "timeout_seconds": 600}'
            />
          </label>
          <div className="span-2">
            <span className="admin-field-label">能力</span>
            <div className="admin-checks">
              {CAPABILITIES.map((value) => (
                <label className="admin-check" key={value}>
                  <input
                    type="checkbox"
                    name="capability"
                    value={value}
                    defaultChecked={value === "tools" || value === "streaming"}
                  />{" "}
                  {CAPABILITY_LABEL[value] ?? value}
                </label>
              ))}
            </div>
          </div>
          <div className="admin-form-actions">
            <button className="btn" type="button" onClick={() => setFormOpen((open) => !open)}>
              取消
            </button>
            <button className="btn primary" type="submit" disabled={busy === "harness"}>
              创建 Harness
            </button>
          </div>
          <p className="admin-hint">
            Harness 只描述执行框架与能力；模型由 Model Profile 单独配置。凭证只保存引用名，不保存密钥值。
          </p>
        </form>
      </section>
    );
  }

  function providerForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>添加模型供应商</h2>
          <button
            className="more"
            type="button"
            onClick={() => setProviderFormOpen((open) => !open)}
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
              placeholder="OPENAI_API_KEY（环境变量名，不是密钥）"
            />
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => setProviderFormOpen((open) => !open)}
            >
              取消
            </button>
            <button className="btn primary" type="submit">
              保存供应商
            </button>
          </div>
        </form>
      </section>
    );
  }

  function profileForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>添加模型 Profile</h2>
          <button className="more" type="button" onClick={() => setProfileFormOpen((open) => !open)}>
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
            <select name="provider_id" required>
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
            模型
            <input name="model" required maxLength={160} placeholder="例如 doubao-seed-1.6" />
          </label>
          <label>
            上下文窗口
            <input name="context_window" type="number" min="0" defaultValue={0} />
          </label>
          <div className="admin-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => setProfileFormOpen((open) => !open)}
            >
              取消
            </button>
            <button className="btn primary" type="submit" disabled={providers.length === 0}>
              保存 Profile
            </button>
          </div>
          <p className="admin-hint">
            先添加供应商，再创建 Profile。Harness 绑定 Profile 后，Agent 版本才能固定具体模型。
          </p>
        </form>
      </section>
    );
  }

  const enabled = harnesses.filter((harness) => harness.enabled).length;
  const withModel = harnesses.filter((harness) => harness.default_model_profile_id).length;

  return (
    <section className="view active" data-panel="harnesses">
      <AdminHead
        title="Harness Center"
        desc="配置执行框架与模型 Profile；两者解耦，Agent 版本再决定具体组合。"
        actions={
          <>
            <button className="btn" type="button" onClick={() => void load()}>
              刷新
            </button>
            <button
              className="btn"
              type="button"
              onClick={() => setProviderFormOpen((open) => !open)}
            >
              模型供应商
            </button>
            <button
              className="btn"
              type="button"
              onClick={() => setProfileFormOpen((open) => !open)}
            >
              模型 Profile
            </button>
            <button className="btn primary" type="button" onClick={() => setFormOpen((open) => !open)}>
              ＋ 新建 Harness
            </button>
          </>
        }
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {providers.length === 0 ? (
        <AdminInsight text="还没有模型供应商：先添加供应商和 Profile，Harness 才有可绑定的模型。" />
      ) : harnesses.length === 0 ? (
        <AdminInsight text="还没有 Harness：至少创建一个 native Harness，Agent 才能选择执行框架。" />
      ) : withModel < enabled ? (
        <AdminInsight
          text={`${enabled} 个 Harness 启用，其中 ${withModel} 个绑定了模型 Profile；未绑定的仍使用全局默认模型。`}
          tone="warn"
        />
      ) : (
        <AdminInsight
          text={`${enabled} 个 Harness 可用，均绑定了模型 Profile；Agent 版本会固定 Harness + 模型组合。`}
          tone="ok"
        />
      )}

      <AdminStats
        cells={[
          { label: "Harness", value: harnesses.length },
          { label: "启用", value: enabled },
          { label: "模型供应商", value: providers.length },
          { label: "Model Profile", value: profiles.length },
        ]}
      />

      {providerFormOpen ? providerForm() : null}
      {profileFormOpen ? profileForm() : null}
      {formOpen ? harnessForm() : null}

      <div className="admin-split">
        <div className="admin-stack">
          <AdminPanel title="Harness 注册表" more={`${harnesses.length} 个`}>
            {loading && harnesses.length === 0 ? (
              <div className="muted-box">正在读取 Harness…</div>
            ) : harnesses.length === 0 ? (
              <Empty title="还没有 Harness" hint="创建 native Harness 即可让 Agent 绑定执行框架" />
            ) : (
              <div className="admin-list">{harnesses.map((harness) => harnessRow(harness))}</div>
            )}
          </AdminPanel>
        </div>

        <div className="admin-stack">
          <AdminPanel title="模型供应商" more={`${providers.length} 个`}>
            {providers.length === 0 ? (
              <Empty title="没有供应商" hint="添加 OpenAI 兼容或自定义供应商" />
            ) : (
              <div className="admin-list">
                {providers.map((provider) => (
                  <div className="admin-block" key={provider.id}>
                    <div className="admin-row">
                      <div className="admin-row-main">
                        <div className="task-name">{provider.name}</div>
                        <div className="task-sub">{provider.base_url || "使用 SDK 默认地址"}</div>
                        <div className="admin-meta">
                          <span className="chip">{provider.kind}</span>
                          <span className={`chip${provider.auth_ref ? " ok" : " warn"}`}>
                            {provider.auth_ref ? `凭证 ${provider.auth_ref}` : "未配置凭证"}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </AdminPanel>

          <AdminPanel title="Model Profile" more={`${profiles.length} 个`}>
            {profiles.length === 0 ? (
              <Empty title="没有 Profile" hint="为供应商添加一个默认模型" />
            ) : (
              <div className="admin-list">
                {profiles.map((profile) => (
                  <div className="admin-block" key={profile.id}>
                    <div className="admin-row">
                      <div className="admin-row-main">
                        <div className="task-name">{profile.name}</div>
                        <div className="task-sub">
                          {profile.provider_name} · {profile.model}
                        </div>
                        <div className="admin-meta">
                          <span className={`chip${profile.enabled ? " ok" : ""}`}>
                            {profile.enabled ? "启用" : "停用"}
                          </span>
                          {profile.context_window ? (
                            <span className="chip">
                              {profile.context_window.toLocaleString()} ctx
                            </span>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </AdminPanel>
        </div>
      </div>

      <p className="table-foot">
        Harness 与模型 Provider 分离；凭证只存引用。非 native Harness 会以子进程执行，运行记录与事件进入统一执行时间线。
      </p>
    </section>
  );
}
