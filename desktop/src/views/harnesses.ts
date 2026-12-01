import type { Harness, ModelProfile, ModelProvider } from "../types";
import { emptyState, esc } from "../ui";
import { adminHead, adminInsight, adminPanel, adminStats } from "./admin";

export interface HarnessesInput {
  harnesses: Harness[];
  providers: ModelProvider[];
  profiles: ModelProfile[];
  loading: boolean;
  error: string | null;
  formOpen: boolean;
  providerFormOpen: boolean;
  profileFormOpen: boolean;
  busy: string | null;
  editingConfigId: string | null;
  configDraft: string;
  configSaving: boolean;
}

const CAPABILITY_LABEL: Record<string, string> = {
  streaming: "流式",
  tools: "工具",
  checkpoint: "检查点",
  resume: "恢复",
  approval: "审批",
  sandbox: "沙箱",
};

function capabilityChip(value: string): string {
  return `<span class="chip">${esc(CAPABILITY_LABEL[value] ?? value)}</span>`;
}

function harnessRow(harness: Harness, input: HarnessesInput): string {
  const busy = input.busy;
  const config = harness.config ?? {};
  const protocol =
    typeof config.protocol === "string"
      ? config.protocol
      : harness.kind === "native"
        ? "native"
        : "ipx-jsonl";
  const command = Array.isArray(config.command)
    ? config.command.map(String).join(" ")
    : "";
  return `<div class="admin-block">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(harness.name)} <span class="admin-version">v${esc(harness.version)}</span></div>
        <div class="task-sub">${esc(harness.description || "没有描述")}</div>
        <div class="admin-meta">
          <span class="chip">${esc(harness.kind)}</span>
          <span class="chip${harness.enabled ? " ok" : ""}">${harness.enabled ? "已启用" : "已停用"}</span>
          <span class="chip">${esc(protocol)}</span>
          ${command ? `<span class="chip" title="${esc(command)}">${esc(command.length > 48 ? `${command.slice(0, 48)}…` : command)}</span>` : ""}
          ${harness.default_model_profile_name ? `<span class="chip">模型 ${esc(harness.default_model_profile_name)}</span>` : `<span class="chip warn">未绑定模型</span>`}
          ${harness.capabilities.map(capabilityChip).join("")}
        </div>
      </div>
      <div class="admin-row-actions">
        ${harness.kind === "native" ? "" : `<button class="btn sm" type="button" data-harness-config-edit="${esc(harness.id)}" ${busy === harness.id ? "disabled" : ""}>配置</button>`}
        <button class="btn sm" type="button" data-harness-toggle="${esc(harness.id)}" data-harness-enabled="${harness.enabled ? "true" : "false"}" ${busy === harness.id ? "disabled" : ""}>
          ${harness.enabled ? "停用" : "启用"}
        </button>
      </div>
    </div>
    ${
      input.editingConfigId === harness.id
        ? `<form class="admin-form harness-config-editor" data-form="harness-config-update" data-harness-id="${esc(harness.id)}">
            <label class="span-2">运行配置（JSON）
              <textarea name="config" rows="5" spellcheck="false">${esc(input.configDraft)}</textarea>
            </label>
            <div class="admin-form-actions">
              <button class="btn" type="button" data-harness-config-cancel>取消</button>
              <button class="btn primary" type="submit" ${input.configSaving ? "disabled" : ""}>${input.configSaving ? "保存中…" : "保存配置"}</button>
            </div>
            <p class="admin-hint">保存后立即影响新启动的 Run；已运行中的 Run 不会改变。</p>
          </form>`
        : ""
    }
  </div>`;
}

function harnessForm(input: HarnessesInput): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>新建 Harness</h2>
      <button class="more" type="button" data-harness-form-toggle>收起</button></div>
    <form class="admin-form" data-form="harness-create">
      <label>名称
        <input name="name" required maxlength="120" placeholder="例如 Native Loop" />
      </label>
      <label>类型
        <select name="kind">
          <option value="native">native · 内置执行循环</option>
          <option value="openhands">openhands</option>
          <option value="codex">codex</option>
          <option value="custom">custom</option>
        </select>
      </label>
      <label>版本
        <input name="version" required maxlength="32" value="1" />
      </label>
      <label>默认模型 Profile
        <select name="default_model_profile_id">
          <option value="">暂不绑定</option>
          ${input.profiles
            .filter((profile) => profile.enabled)
            .map((profile) => `<option value="${esc(profile.id)}">${esc(profile.name)} · ${esc(profile.model)}</option>`)
            .join("")}
        </select>
      </label>
      <label class="span-2">描述
        <input name="description" maxlength="1000" placeholder="这个 Harness 适合什么任务" />
      </label>
      <label class="span-2">运行配置（JSON，仅外部 Harness 必填）
        <textarea name="config" rows="4" spellcheck="false" placeholder='{"command": ["python3", "/path/to/harness.py"], "protocol": "ipx-jsonl", "timeout_seconds": 600}'></textarea>
      </label>
      <div class="span-2">
        <span class="admin-field-label">能力</span>
        <div class="admin-checks">
          ${["streaming", "tools", "checkpoint", "resume", "approval", "sandbox"]
            .map((value) => `<label class="admin-check"><input type="checkbox" name="capability" value="${value}" ${value === "tools" || value === "streaming" ? "checked" : ""} /> ${esc(CAPABILITY_LABEL[value] ?? value)}</label>`)
            .join("")}
        </div>
      </div>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-harness-form-toggle>取消</button>
        <button class="btn primary" type="submit" ${input.busy === "harness" ? "disabled" : ""}>创建 Harness</button>
      </div>
      <p class="admin-hint">Harness 只描述执行框架与能力；模型由 Model Profile 单独配置。凭证只保存引用名，不保存密钥值。</p>
    </form>
  </section>`;
}

function providerForm(): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>添加模型供应商</h2>
      <button class="more" type="button" data-provider-form-toggle>收起</button></div>
    <form class="admin-form" data-form="model-provider-create">
      <label>名称
        <input name="name" required maxlength="120" placeholder="例如 OpenAI" />
      </label>
      <label>协议
        <select name="kind">
          <option value="openai-compatible">openai-compatible</option>
          <option value="anthropic">anthropic</option>
          <option value="custom">custom</option>
        </select>
      </label>
      <label class="span-2">Base URL
        <input name="base_url" maxlength="1024" placeholder="https://api.example.com/v1（可留空）" />
      </label>
      <label class="span-2">凭证引用
        <input name="auth_ref" maxlength="200" placeholder="OPENAI_API_KEY（环境变量名，不是密钥）" />
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-provider-form-toggle>取消</button>
        <button class="btn primary" type="submit">保存供应商</button>
      </div>
    </form>
  </section>`;
}

function profileForm(input: HarnessesInput): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>添加模型 Profile</h2>
      <button class="more" type="button" data-profile-form-toggle>收起</button></div>
    <form class="admin-form" data-form="model-profile-create">
      <label>供应商
        <select name="provider_id" required>
          ${input.providers.map((provider) => `<option value="${esc(provider.id)}">${esc(provider.name)}</option>`).join("")}
        </select>
      </label>
      <label>名称
        <input name="name" required maxlength="120" placeholder="例如 default" />
      </label>
      <label>模型
        <input name="model" required maxlength="160" placeholder="例如 doubao-seed-1.6" />
      </label>
      <label>上下文窗口
        <input name="context_window" type="number" min="0" value="0" />
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-profile-form-toggle>取消</button>
        <button class="btn primary" type="submit" ${input.providers.length === 0 ? "disabled" : ""}>保存 Profile</button>
      </div>
      <p class="admin-hint">先添加供应商，再创建 Profile。Harness 绑定 Profile 后，Agent 版本才能固定具体模型。</p>
    </form>
  </section>`;
}

export function renderHarnesses(input: HarnessesInput): string {
  const enabled = input.harnesses.filter((harness) => harness.enabled).length;
  const withModel = input.harnesses.filter((harness) => harness.default_model_profile_id).length;

  return `${adminHead(
    "Harness Center",
    "配置执行框架与模型 Profile；两者解耦，Agent 版本再决定具体组合。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn" type="button" data-provider-form-toggle>模型供应商</button>
     <button class="btn" type="button" data-profile-form-toggle>模型 Profile</button>
     <button class="btn primary" type="button" data-harness-form-toggle>＋ 新建 Harness</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    input.providers.length === 0
      ? adminInsight("还没有模型供应商：先添加供应商和 Profile，Harness 才有可绑定的模型。")
      : input.harnesses.length === 0
        ? adminInsight("还没有 Harness：至少创建一个 native Harness，Agent 才能选择执行框架。")
        : withModel < enabled
          ? adminInsight(`${enabled} 个 Harness 启用，其中 ${withModel} 个绑定了模型 Profile；未绑定的仍使用全局默认模型。`, "warn")
          : adminInsight(`${enabled} 个 Harness 可用，均绑定了模型 Profile；Agent 版本会固定 Harness + 模型组合。`, "ok")
  }

  ${adminStats([
    { label: "Harness", value: input.harnesses.length },
    { label: "启用", value: enabled },
    { label: "模型供应商", value: input.providers.length },
    { label: "Model Profile", value: input.profiles.length },
  ])}

  ${input.providerFormOpen ? providerForm() : ""}
  ${input.profileFormOpen ? profileForm(input) : ""}
  ${input.formOpen ? harnessForm(input) : ""}

  <div class="admin-split">
    <div class="admin-stack">
      ${adminPanel(
        "Harness 注册表",
        input.loading && input.harnesses.length === 0
          ? `<div class="muted-box">正在读取 Harness…</div>`
          : input.harnesses.length === 0
            ? emptyState("还没有 Harness", "创建 native Harness 即可让 Agent 绑定执行框架")
            : `<div class="admin-list">${input.harnesses.map((harness) => harnessRow(harness, input)).join("")}</div>`,
        `${input.harnesses.length} 个`,
      )}
    </div>

    <div class="admin-stack">
      ${adminPanel(
        "模型供应商",
        input.providers.length === 0
          ? emptyState("没有供应商", "添加 OpenAI 兼容或自定义供应商")
          : `<div class="admin-list">${input.providers
              .map(
                (provider) => `<div class="admin-block"><div class="admin-row">
                  <div class="admin-row-main">
                    <div class="task-name">${esc(provider.name)}</div>
                    <div class="task-sub">${esc(provider.base_url || "使用 SDK 默认地址")}</div>
                    <div class="admin-meta">
                      <span class="chip">${esc(provider.kind)}</span>
                      <span class="chip${provider.auth_ref ? " ok" : " warn"}">${provider.auth_ref ? `凭证 ${esc(provider.auth_ref)}` : "未配置凭证"}</span>
                    </div>
                  </div>
                </div></div>`,
              )
              .join("")}</div>`,
        `${input.providers.length} 个`,
      )}

      ${adminPanel(
        "Model Profile",
        input.profiles.length === 0
          ? emptyState("没有 Profile", "为供应商添加一个默认模型")
          : `<div class="admin-list">${input.profiles
              .map(
                (profile) => `<div class="admin-block"><div class="admin-row">
                  <div class="admin-row-main">
                    <div class="task-name">${esc(profile.name)}</div>
                    <div class="task-sub">${esc(profile.provider_name)} · ${esc(profile.model)}</div>
                    <div class="admin-meta">
                      <span class="chip${profile.enabled ? " ok" : ""}">${profile.enabled ? "启用" : "停用"}</span>
                      ${profile.context_window ? `<span class="chip">${profile.context_window.toLocaleString()} ctx</span>` : ""}
                    </div>
                  </div>
                </div></div>`,
              )
              .join("")}</div>`,
        `${input.profiles.length} 个`,
      )}
    </div>
  </div>

  <p class="table-foot">Harness 与模型 Provider 分离；凭证只存引用。非 native Harness 会以子进程执行，运行记录与事件进入统一执行时间线。</p>`;
}
