import { useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import type { PluginItem } from "../../types";
import { ContentPanel, DataRow, EmptyHint, PageHeader, PrimaryButton, SearchField } from "../content";
import type { Notify } from "../Toast";

export function PluginsPage({ notify }: { notify: Notify }) {
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useMemo(() => async () => {
    try {
      setPlugins(await api.plugins());
    } catch (error) {
      notify(error instanceof Error ? error.message : "插件加载失败");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggle(plugin: PluginItem) {
    try {
      await api.updatePlugin(plugin.id, { enabled: !plugin.enabled });
      notify(plugin.enabled ? "插件已停用" : "插件已启用");
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "操作失败");
    }
  }

  async function remove(plugin: PluginItem) {
    if (!window.confirm(`删除插件「${plugin.name}」？`)) return;
    try {
      await api.deletePlugin(plugin.id);
      notify("插件已删除");
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setSaving(true);
    try {
      await api.registerPlugin({
        name: String(data.get("name") || ""),
        key: String(data.get("key") || ""),
        kind: String(data.get("kind") || "product"),
        version: String(data.get("version") || "1.0.0"),
        description: String(data.get("description") || ""),
      });
      notify("插件已注册");
      setFormOpen(false);
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "注册失败");
    } finally {
      setSaving(false);
    }
  }

  const visible = plugins.filter((plugin) =>
    `${plugin.name} ${plugin.key} ${plugin.kind}`.toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <div className="cx-page">
      <PageHeader
        title="插件管理"
        subtitle="登记扩展 IPX 产品能力的插件，统一启停与治理；执行沙箱与权限由各自能力承担。"
        actions={<PrimaryButton onClick={() => setFormOpen((open) => !open)}>注册插件</PrimaryButton>}
      />
      <ContentPanel title="插件列表" detail={`共 ${plugins.length} 个插件`}>
        <SearchField value={query} onChange={setQuery} placeholder="搜索插件名称或类型" />
        {loading ? (
          <EmptyHint>加载中…</EmptyHint>
        ) : visible.length === 0 ? (
          <EmptyHint>暂无插件，点击右上角「注册插件」登记第一个扩展。</EmptyHint>
        ) : (
          <ul className="cx-admin-list">
            {visible.map((plugin) => (
              <li key={plugin.id}>
                <DataRow
                  name={plugin.name}
                  detail={`${plugin.key} · ${plugin.kind} · v${plugin.version}${plugin.description ? ` · ${plugin.description}` : ""}`}
                  state={plugin.enabled ? "启用" : "停用"}
                  tone={plugin.enabled ? "ok" : "neutral"}
                  action={plugin.enabled ? "停用" : "启用"}
                  onAction={() => void toggle(plugin)}
                >
                  <button type="button" className="cx-link" onClick={() => void remove(plugin)}>删除</button>
                </DataRow>
              </li>
            ))}
          </ul>
        )}
      </ContentPanel>

      {formOpen && (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={(event) => void register(event)}>
            <h3>注册插件</h3>
            <label>名称<input name="name" required maxLength={200} /></label>
            <label>标识 key（可选，默认由名称生成）<input name="key" maxLength={128} placeholder="如 knowledge-graph" /></label>
            <label>类型<select name="kind"><option value="product">product</option><option value="knowledge">knowledge</option><option value="agent">agent</option><option value="analytics">analytics</option></select></label>
            <label>版本<input name="version" defaultValue="1.0.0" maxLength={64} /></label>
            <label>描述<input name="description" maxLength={1000} /></label>
            <div className="cx-dialog-actions">
              <button type="button" className="cx-link" onClick={() => setFormOpen(false)}>取消</button>
              <PrimaryButton type="submit" disabled={saving}>{saving ? "注册中…" : "注册"}</PrimaryButton>
            </div>
          </form>
        </dialog>
      )}
    </div>
  );
}
