import { useCallback, useEffect, useState } from "react";

import type { Harness, ModelProfile, ModelProvider } from "../../types";
import { toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";
import { Button, EmptyState, ErrorState, Input, Insight, LoadingState, PageHead, Panel, Select, StatsRow, Textarea } from "../ui";

const CAPABILITY_LABEL: Record<string, string> = {
  streaming: "流式",
  tools: "工具",
  checkpoint: "检查点",
  resume: "恢复",
  approval: "审批",
  sandbox: "沙箱",
};

const CAPABILITIES = ["streaming", "tools", "checkpoint", "resume", "approval", "sandbox"];

const VERIFICATION_LABEL: Record<string, string> = {
  verified: "已通过",
  unverified: "未验证",
  unsupported: "不支持",
  failed: "失败",
};

function capabilityChip(value: string) {
  return (
    <span className="chip" key={value}>
      {CAPABILITY_LABEL[value] ?? value}
    </span>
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
        const kind = text("kind") || "native";
        // native Harness 由内置执行循环驱动，服务端不接受任何运行配置；
        // 外部 Harness 才需要 command 列表。
        if (kind !== "native" && config === null) {
          toast("外部 Harness 需要填写运行配置 JSON", "warn");
          return;
        }
        await client.request("/harnesses", {
          method: "POST",
          body: {
            name,
            kind,
            version: text("version") || "1",
            description: text("description"),
            default_model_profile_id: text("default_model_profile_id") || null,
            capabilities: data.getAll("capability").map(String),
            config: kind === "native" ? {} : config,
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
    const declared = harness.declared_capabilities ?? {};
    const proxyProtocols = Array.isArray(declared.tool_proxy_protocols)
      ? declared.tool_proxy_protocols.map(String)
      : [];
    const verified = harness.verified_capabilities;
    const effective = harness.effective_capabilities;
    const isolationReady = verified
      ? verified.filesystem_isolation &&
        verified.network_isolation &&
        verified.process_isolation &&
        verified.resource_limits &&
        verified.credential_isolation
      : false;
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
              {proxyProtocols.map((proxyProtocol) => (
                <span
                  className="chip"
                  key={`proxy-${proxyProtocol}`}
                  title="Harness 声明的工具代理协议；声明不等于授权"
                >
                  声明 {proxyProtocol}
                </span>
              ))}
              {verified ? (
                <span
                  className={`chip${verified.verification_status === "verified" ? " ok" : " warn"}`}
                  title={verified.failure_reason || `验证来源 ${verified.verification_source}`}
                >
                  验证 {VERIFICATION_LABEL[verified.verification_status] ?? verified.verification_status}
                </span>
              ) : null}
              {verified ? (
                <span
                  className={`chip${isolationReady ? " ok" : " warn"}`}
                  title={
                    isolationReady
                      ? "文件 / 网络 / 进程隔离与资源限制已通过验证"
                      : "当前部署没有 OS 级执行隔离，外部 Harness 工具保持 fail-closed"
                  }
                >
                  隔离 {isolationReady ? "已启用" : "未启用"}
                </span>
              ) : null}
              {effective ? (
                <span
                  className={`chip${effective.controlled_tool_execution ? " ok" : " warn"}`}
                  title={effective.tool_proxy_disabled_reason || "受控工具执行状态"}
                >
                  工具代理 {effective.controlled_tool_execution ? "已启用" : "未启用"}
                </span>
              ) : null}
            </div>
          </div>
          <div className="admin-row-actions">
            {harness.kind === "native" ? null : (
              <Button size="sm" type="button"
                disabled={busy === harness.id}
                onClick={() => {
                  setEditingConfigId(harness.id);
                  setConfigDraft(JSON.stringify(harness.config ?? {}, null, 2));
                }}
              >
                配置
              </Button>
            )}
            <Button size="sm" type="button"
              disabled={busy === harness.id}
              onClick={() => void toggleHarness(harness)}
            >
              {harness.enabled ? "停用" : "启用"}
            </Button>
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
            <Textarea
              label="运行配置（JSON）"
              fieldClassName="span-2"
              name="config"
              rows={5}
              spellCheck={false}
              value={configDraft}
              onChange={(event) => setConfigDraft(event.target.value)}
            />
            <div className="admin-form-actions">
              <Button type="button"
                onClick={() => {
                  setEditingConfigId(null);
                  setConfigDraft("");
                }}
              >
                取消
              </Button>
              <Button variant="primary" type="submit" disabled={configSaving}>
                {configSaving ? "保存中…" : "保存配置"}
              </Button>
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
          <Input label="名称" name="name" required maxLength={120} placeholder="例如 Native Loop" />
          <Select label="类型" name="kind">
            <option value="native">native · 内置执行循环</option>
            <option value="openhands">openhands</option>
            <option value="codex">codex</option>
            <option value="custom">custom</option>
          </Select>
          <Input label="版本" name="version" required maxLength={32} defaultValue="1" />
          <Select label="默认模型 Profile" name="default_model_profile_id">
            <option value="">暂不绑定</option>
            {profiles
              .filter((profile) => profile.enabled)
              .map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name} · {profile.model}
                </option>
              ))}
          </Select>
          <Input label="描述" fieldClassName="span-2" name="description" maxLength={1000} placeholder="这个 Harness 适合什么任务" />
          <Textarea
            label="运行配置（JSON，仅外部 Harness 必填）"
            fieldClassName="span-2"
            name="config"
            rows={4}
            spellCheck={false}
            placeholder='{"command": ["python3", "/path/to/harness.py"], "protocol": "ipx-jsonl", "timeout_seconds": 600}'
          />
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
            <Button type="button" onClick={() => setFormOpen((open) => !open)}>
              取消
            </Button>
            <Button variant="primary" type="submit" disabled={busy === "harness"}>
              创建 Harness
            </Button>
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
          <Input label="名称" name="name" required maxLength={120} placeholder="例如 OpenAI" />
          <Select label="协议" name="kind">
            <option value="openai-compatible">openai-compatible</option>
            <option value="anthropic">anthropic</option>
            <option value="custom">custom</option>
          </Select>
          <Input
            label="Base URL"
            fieldClassName="span-2"
            name="base_url"
            maxLength={1024}
            placeholder="https://api.example.com/v1（可留空）"
          />
          <Input
            label="凭证引用"
            fieldClassName="span-2"
            name="auth_ref"
            maxLength={200}
            placeholder="OPENAI_API_KEY（环境变量名，不是密钥）"
          />
          <div className="admin-form-actions">
            <Button type="button"
              onClick={() => setProviderFormOpen((open) => !open)}
            >
              取消
            </Button>
            <Button variant="primary" type="submit">
              保存供应商
            </Button>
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
          <Select label="供应商" name="provider_id" required>
            {providers.map((provider) => (
              <option key={provider.id} value={provider.id}>
                {provider.name}
              </option>
            ))}
          </Select>
          <Input label="名称" name="name" required maxLength={120} placeholder="例如 default" />
          <Input label="模型" name="model" required maxLength={160} placeholder="例如 doubao-seed-1.6" />
          <Input label="上下文窗口" name="context_window" type="number" min="0" defaultValue={0} />
          <div className="admin-form-actions">
            <Button type="button"
              onClick={() => setProfileFormOpen((open) => !open)}
            >
              取消
            </Button>
            <Button variant="primary" type="submit" disabled={providers.length === 0}>
              保存 Profile
            </Button>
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
      <PageHead
        title="Harness Center"
        description="配置执行框架与模型 Profile；两者解耦，Agent 版本再决定具体组合。"
        meta={<span className="admin-scope"><i />租户级</span>}
        actions={
          <>
            <Button variant="ghost" type="button" onClick={() => goBack("more")}>
              ← 返回
            </Button>
            <Button type="button" onClick={() => void load()}>
              刷新
            </Button>
            <Button type="button"
              onClick={() => setProviderFormOpen((open) => !open)}
            >
              模型供应商
            </Button>
            <Button type="button"
              onClick={() => setProfileFormOpen((open) => !open)}
            >
              模型 Profile
            </Button>
            <Button variant="primary" type="button" onClick={() => setFormOpen((open) => !open)}>
              ＋ 新建 Harness
            </Button>
          </>
        }
      />

      {error ? <ErrorState title="Harness 配置读取失败" message={error} retry={() => void load()} /> : null}

      {providers.length === 0 ? (
        <Insight text="还没有模型供应商：先添加供应商和 Profile，Harness 才有可绑定的模型。" />
      ) : harnesses.length === 0 ? (
        <Insight text="还没有 Harness：至少创建一个 native Harness，Agent 才能选择执行框架。" />
      ) : withModel < enabled ? (
        <Insight
          text={`${enabled} 个 Harness 启用，其中 ${withModel} 个绑定了模型 Profile；未绑定的仍使用全局默认模型。`}
          tone="warn"
        />
      ) : (
        <Insight
          text={`${enabled} 个 Harness 可用，均绑定了模型 Profile；Agent 版本会固定 Harness + 模型组合。`}
          tone="ok"
        />
      )}

      <StatsRow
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
          <Panel title="Harness 注册表" actions={`${harnesses.length} 个`}>
            {loading && harnesses.length === 0 ? (
              <LoadingState label="正在读取 Harness" rows={3} />
            ) : harnesses.length === 0 ? (
              <EmptyState title="还没有 Harness" description="创建 native Harness 即可让 Agent 绑定执行框架" />
            ) : (
              <div className="admin-list">{harnesses.map((harness) => harnessRow(harness))}</div>
            )}
          </Panel>
        </div>

        <div className="admin-stack">
          <Panel title="模型供应商" actions={`${providers.length} 个`}>
            {providers.length === 0 ? (
              <EmptyState title="没有供应商" description="添加 OpenAI 兼容或自定义供应商" />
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
          </Panel>

          <Panel title="Model Profile" actions={`${profiles.length} 个`}>
            {profiles.length === 0 ? (
              <EmptyState title="没有 Profile" description="为供应商添加一个默认模型" />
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
          </Panel>
        </div>
      </div>

      <p className="table-foot">
        Harness 与模型 Provider 分离；凭证只存引用。非 native Harness 会以子进程执行，运行记录与事件进入统一执行时间线。
      </p>
    </section>
  );
}
