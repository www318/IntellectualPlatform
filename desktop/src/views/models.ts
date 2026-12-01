import type { ModelProfile, ModelProvider } from "../types";
import { emptyState, esc, fmtTime } from "../ui";
import { adminHead, adminInsight, adminPanel, adminStats } from "./admin";

export interface ModelsInput {
  providers: ModelProvider[];
  profiles: ModelProfile[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  providerFormOpen: boolean;
  profileFormOpen: boolean;
  editingProvider: ModelProvider | null;
  editingProfile: ModelProfile | null;
  profileProviderId: string;
  canManage: boolean;
}

function providerCard(
  provider: ModelProvider,
  profiles: ModelProfile[],
  canManage: boolean,
  busy: string | null,
): string {
  const own = profiles.filter((profile) => profile.provider_id === provider.id);
  return `<div class="model-provider-card">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(provider.name)}
          <span class="chip${provider.status === "active" ? " ok" : ""}">${provider.status === "active" ? "启用" : "停用"}</span>
        </div>
        <div class="task-sub mono">${esc(provider.kind)} · ${esc(provider.base_url || "SDK 默认地址")}</div>
        <div class="admin-meta">
          <span class="chip${provider.auth_ref ? " ok" : " warn"}">${provider.auth_ref ? `凭证 ${esc(provider.auth_ref)}` : "未配置凭证"}</span>
          <span class="chip">${own.length} 个 Profile</span>
          <span class="chip">更新 ${esc(fmtTime(provider.updated_at))}</span>
        </div>
      </div>
      ${
        canManage
          ? `<div class="admin-row-actions">
              <button class="btn sm" type="button" data-model-provider-edit="${esc(provider.id)}">编辑</button>
              <button class="btn sm" type="button" data-model-profile-new="${esc(provider.id)}">＋ Profile</button>
              <button class="btn sm danger" type="button" data-model-provider-delete="${esc(provider.id)}" ${busy === provider.id ? "disabled" : ""}>删除</button>
            </div>`
          : ""
      }
    </div>
    ${
      own.length > 0
        ? `<div class="model-profile-list">${own
            .map(
              (profile) => `<div class="model-profile-row">
                <span class="mono">${esc(profile.name)}</span>
                <span class="mono muted">${esc(profile.model)}</span>
                <span class="chip${profile.enabled ? " ok" : ""}">${profile.enabled ? "启用" : "停用"}</span>
                <span class="muted">${profile.context_window ? `${profile.context_window.toLocaleString()} ctx` : "—"}</span>
                ${
                  canManage
                    ? `<span class="model-profile-actions">
                        <button class="link-btn" type="button" data-model-profile-edit="${esc(profile.id)}">编辑</button>
                        <button class="link-btn danger" type="button" data-model-profile-delete="${esc(profile.id)}">删除</button>
                      </span>`
                    : ""
                }
              </div>`,
            )
            .join("")}</div>`
        : `<div class="model-provider-empty">还没有 Profile；Harness 只能绑定这里登记的模型。</div>`
    }
  </div>`;
}

function createProviderForm(_input: ModelsInput): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>添加模型供应商</h2>
      <button class="more" type="button" data-model-provider-form-close>收起</button></div>
    <form class="admin-form" data-form="model-provider-create">
      <label>名称<input name="name" required maxlength="120" placeholder="例如 OpenAI" /></label>
      <label>协议
        <select name="kind">
          <option value="openai-compatible">openai-compatible</option>
          <option value="anthropic">anthropic</option>
          <option value="custom">custom</option>
        </select>
      </label>
      <label class="span-2">Base URL<input name="base_url" maxlength="1024" placeholder="https://api.example.com/v1（可留空）" /></label>
      <label class="span-2">凭证引用<input name="auth_ref" maxlength="200" pattern="[A-Z][A-Z0-9_]{2,80}" placeholder="OPENAI_API_KEY（环境变量名，不是密钥）" title="必须以大写字母开头，只包含大写字母、数字和下划线" /></label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-model-provider-form-close>取消</button>
        <button class="btn primary" type="submit">保存供应商</button>
      </div>
      <p class="admin-hint">只保存凭证引用名；真实密钥放在部署环境的 Secret 中，不会写入数据库。</p>
    </form>
  </section>`;
}

function editProviderForm(provider: ModelProvider): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>编辑供应商 · ${esc(provider.name)}</h2>
      <button class="more" type="button" data-model-provider-form-close>收起</button></div>
    <form class="admin-form" data-form="model-provider-update">
      <input type="hidden" name="provider_id" value="${esc(provider.id)}" />
      <label>名称<input name="name" required maxlength="120" value="${esc(provider.name)}" /></label>
      <label>协议
        <select name="kind">
          ${["openai-compatible", "anthropic", "custom"]
            .map((kind) => `<option value="${kind}"${kind === provider.kind ? " selected" : ""}>${kind}</option>`)
            .join("")}
        </select>
      </label>
      <label class="span-2">Base URL<input name="base_url" maxlength="1024" value="${esc(provider.base_url)}" /></label>
      <label class="span-2">凭证引用<input name="auth_ref" maxlength="200" pattern="[A-Z][A-Z0-9_]{2,80}" value="${esc(provider.auth_ref)}" placeholder="OPENAI_API_KEY" title="必须以大写字母开头，只包含大写字母、数字和下划线" /></label>
      <label>状态
        <select name="status">
          <option value="active"${provider.status === "active" ? " selected" : ""}>启用</option>
          <option value="disabled"${provider.status === "disabled" ? " selected" : ""}>停用</option>
        </select>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-model-provider-form-close>取消</button>
        <button class="btn primary" type="submit" ${provider ? "" : "disabled"}>保存修改</button>
      </div>
    </form>
  </section>`;
}

function createProfileForm(input: ModelsInput): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>添加 Model Profile</h2>
      <button class="more" type="button" data-model-profile-form-close>收起</button></div>
    <form class="admin-form" data-form="model-profile-create">
      <label>供应商
        <select name="provider_id" required>
          ${input.providers
            .map(
              (provider) =>
                `<option value="${esc(provider.id)}"${provider.id === input.profileProviderId ? " selected" : ""}>${esc(provider.name)}</option>`,
            )
            .join("")}
        </select>
      </label>
      <label>名称<input name="name" required maxlength="120" placeholder="例如 default" /></label>
      <label>模型 ID<input name="model" required maxlength="160" placeholder="例如 deepseek-flash" /></label>
      <label>上下文窗口<input name="context_window" type="number" min="0" value="0" /></label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-model-profile-form-close>取消</button>
        <button class="btn primary" type="submit" ${input.providers.length === 0 ? "disabled" : ""}>保存 Profile</button>
      </div>
      <p class="admin-hint">先有供应商再创建 Profile；Harness 绑定 Profile 后，Agent 版本才能固定具体模型。</p>
      <p class="admin-hint">模型 ID 填供应商 API 的标识（如 deepseek-flash），不是界面上的展示名。</p>
    </form>
  </section>`;
}

function editProfileForm(profile: ModelProfile): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>编辑 Profile · ${esc(profile.name)}</h2>
      <button class="more" type="button" data-model-profile-form-close>收起</button></div>
    <form class="admin-form" data-form="model-profile-update">
      <input type="hidden" name="profile_id" value="${esc(profile.id)}" />
      <label>名称<input name="name" required maxlength="120" value="${esc(profile.name)}" /></label>
      <label>模型 ID<input name="model" required maxlength="160" value="${esc(profile.model)}" /></label>
      <label>上下文窗口<input name="context_window" type="number" min="0" value="${profile.context_window}" /></label>
      <label class="admin-check span-2"><input type="checkbox" name="enabled"${profile.enabled ? " checked" : ""} /> 启用该 Profile</label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-model-profile-form-close>取消</button>
        <button class="btn primary" type="submit">保存修改</button>
      </div>
      <p class="admin-hint">模型 ID 填供应商 API 的标识（如 deepseek-flash），不是界面上的展示名。</p>
    </form>
  </section>`;
}

export function renderModels(input: ModelsInput): string {
  const active = input.providers.filter((provider) => provider.status === "active").length;
  const enabledProfiles = input.profiles.filter((profile) => profile.enabled).length;

  return `${adminHead(
    "模型服务",
    "管理模型供应商与 Model Profile；Harness 与 Agent 版本只引用 Profile，不直接持有密钥。",
    `${input.canManage ? `<button class="btn" type="button" data-model-provider-form-open>添加供应商</button>` : ""}
     ${input.canManage ? `<button class="btn" type="button" data-model-profile-form-open ${input.providers.length === 0 ? "disabled" : ""}>添加 Profile</button>` : ""}
     <button class="btn" type="button" data-refresh>刷新</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}
  ${!input.canManage ? adminInsight("你是普通成员：可以查看模型配置，写操作仅限租户管理员。") : ""}

  ${adminStats([
    { label: "供应商", value: input.providers.length },
    { label: "启用", value: active, tone: "ok" },
    { label: "Model Profile", value: input.profiles.length },
    { label: "可用 Profile", value: enabledProfiles },
  ])}

  ${input.editingProvider ? editProviderForm(input.editingProvider) : input.providerFormOpen ? createProviderForm(input) : ""}
  ${input.editingProfile ? editProfileForm(input.editingProfile) : input.profileFormOpen ? createProfileForm(input) : ""}

  ${adminPanel(
    "模型供应商",
    input.loading && input.providers.length === 0
      ? `<div class="panel-body muted-box">正在读取模型供应商…</div>`
      : input.providers.length === 0
        ? emptyState("还没有模型供应商", input.canManage ? "先添加一个 OpenAI 兼容或自定义供应商" : "等待管理员配置")
        : `<div class="panel-body model-provider-list">${input.providers
            .map((provider) => providerCard(provider, input.profiles, input.canManage, input.busy))
            .join("")}</div>`,
    `${input.providers.length} 个`,
  )}

  <p class="table-foot">删除供应商会级联删除其 Profile；Harness 绑定的默认 Profile 会被自动置空。</p>`;
}
