import { useEffect, useState } from "react";

import { api } from "../../api";
import type { DailyIntelligence } from "../../types";
import { ContentPanel, DataRow, EmptyHint, FactList, PageHeader } from "../content";
import type { Notify } from "../Toast";
import { Button } from "../ui";

function today(): string {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function statusText(byStatus: Record<string, number>): string {
  const parts = Object.entries(byStatus).map(([key, value]) => `${key} ${value}`);
  return parts.length ? parts.join(" · ") : "无";
}

export function DailyIntelligencePage({ notify }: { notify: Notify }) {
  const [date, setDate] = useState(today());
  const [data, setData] = useState<DailyIntelligence | null>(null);
  const [loading, setLoading] = useState(true);

  async function load(target: string) {
    setLoading(true);
    try {
      setData(await api.dailyIntelligence(target));
    } catch (error) {
      notify(error instanceof Error ? error.message : "每日情报加载失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load(today());
  }, []);

  return (
    <div className="cx-page">
      <PageHeader
        title="每日情报"
        subtitle="按天汇总 Agent 执行、工作流、Token 消耗、新知识与决策，建立组织每日记录。"
        actions={
          <div className="cx-page-actions">
            <input type="date" className="cx-date-input" value={date} onChange={(event) => setDate(event.target.value)} aria-label="日期" />
            <Button variant="primary" type="button" disabled={loading} onClick={() => void load(date)}>
              {loading ? "加载中…" : "查询"}
            </Button>
          </div>
        }
      />

      {data ? (
        <>
          <ContentPanel title="概览" detail={data.date}>
            <FactList
              facts={[
                { label: "Agent 执行", value: `${data.agents.total} 次（${statusText(data.agents.by_status)}）` },
                { label: "工作流执行", value: `${data.workflows.total} 次（${statusText(data.workflows.by_status)}）` },
                { label: "Token 消耗", value: `输入 ${data.tokens.prompt} · 输出 ${data.tokens.completion}` },
                { label: "成本", value: `$${data.tokens.cost_usd.toFixed(2)}` },
                { label: "新增文档", value: `${data.knowledge.new_documents} 个` },
              ]}
            />
          </ContentPanel>

          <ContentPanel title="活跃 Agent" detail="按当日执行次数排序">
            {data.top_agents.length === 0 ? (
              <EmptyHint>当日暂无 Agent 执行。</EmptyHint>
            ) : (
              <ul className="cx-admin-list">
                {data.top_agents.map((agent) => (
                  <li key={agent.name}><DataRow name={agent.name} state={`${agent.runs} 次`} tone="info" /></li>
                ))}
              </ul>
            )}
          </ContentPanel>

          <ContentPanel title="决策与变更" detail="来自审计日志">
            {data.decisions.length === 0 ? (
              <EmptyHint>当日暂无决策记录。</EmptyHint>
            ) : (
              <ul className="cx-admin-list">
                {data.decisions.map((decision, index) => (
                  <li key={`${decision.resource_id}-${index}`}>
                    <DataRow name={decision.action} detail={`${decision.resource_type} · ${decision.resource_id}`} />
                  </li>
                ))}
              </ul>
            )}
          </ContentPanel>
        </>
      ) : loading ? (
        <EmptyHint>加载中…</EmptyHint>
      ) : (
        <EmptyHint>暂无数据。</EmptyHint>
      )}
    </div>
  );
}
