import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";

import type { KnowledgeBase } from "../types";
import { Icon } from "./Icon";

/** 画布节点：与后端 DAG 定义一一对应，位置只存在画布状态里，不写进定义。 */
type NodeType = "DATA_SET" | "DATA_COPY" | "DATA_MERGE" | "DATA_SUM" | "AGENT_QUERY";

interface CanvasNode {
  id: string;
  type: NodeType;
  data: Record<string, unknown>;
  depends_on: string[];
  condition?: { source: string; operator: "equals" | "not_equals" | "truthy"; value?: unknown };
  retry?: { max_attempts: number };
  timeout_seconds?: number;
}

interface Props {
  value: string;
  onChange: (definition: string) => void;
  knowledgeBases: KnowledgeBase[];
}

const NODE_LABELS: Record<NodeType, string> = {
  DATA_SET: "设置值",
  DATA_COPY: "传递输入",
  DATA_MERGE: "合并列表",
  DATA_SUM: "求和",
  AGENT_QUERY: "知识问答",
};

const NODE_WIDTH = 168;
const NODE_HEIGHT = 62;

function defaultData(type: NodeType, knowledgeBases: KnowledgeBase[]): Record<string, unknown> {
  if (type === "DATA_SET") return { value: "" };
  if (type === "AGENT_QUERY") return { knowledge_base_id: knowledgeBases[0]?.id ?? "", question: "", limit: 5 };
  if (type === "DATA_SUM") return {};
  return {};
}

function parseDefinition(value: string): CanvasNode[] {
  const parsed = JSON.parse(value) as { nodes?: Array<Record<string, unknown>> };
  if (!Array.isArray(parsed.nodes)) throw new Error("定义缺少 nodes 数组");
  return parsed.nodes.map((node) => ({
    id: String(node.id ?? ""),
    type: (String(node.type ?? "DATA_SET") as NodeType),
    data: (node.data as Record<string, unknown>) ?? {},
    depends_on: Array.isArray(node.depends_on) ? node.depends_on.map(String) : [],
    condition: node.condition as CanvasNode["condition"],
    retry: node.retry as CanvasNode["retry"],
    timeout_seconds: node.timeout_seconds as number | undefined,
  }));
}

function serialise(nodes: CanvasNode[]): string {
  return JSON.stringify({
    nodes: nodes.map((node) => {
      const view: Record<string, unknown> = { id: node.id, type: node.type, data: node.data };
      if (node.depends_on.length > 0) view.depends_on = node.depends_on;
      if (node.condition?.source) view.condition = node.condition;
      if (node.retry?.max_attempts) view.retry = node.retry;
      if (node.timeout_seconds) view.timeout_seconds = node.timeout_seconds;
      return view;
    }),
  }, null, 2);
}

function validate(nodes: CanvasNode[]): string {
  const ids = nodes.map((node) => node.id);
  if (new Set(ids).size !== ids.length) return "节点 id 必须唯一";
  if (ids.some((id) => !id.trim())) return "节点 id 不能为空";
  for (const node of nodes) {
    const missing = node.depends_on.filter((dep) => !ids.includes(dep));
    if (missing.length > 0) return `节点 ${node.id} 依赖了不存在的节点：${missing.join("、")}`;
    if (node.depends_on.includes(node.id)) return `节点 ${node.id} 不能依赖自己`;
    if (node.type === "AGENT_QUERY" && !String(node.data.knowledge_base_id ?? "").trim()) {
      return `节点 ${node.id} 需要选择知识库`;
    }
    if (node.type === "AGENT_QUERY" && !String(node.data.question ?? "").trim()) {
      return `节点 ${node.id} 需要填写问题`;
    }
  }
  return "";
}

function layout(index: number): { x: number; y: number } {
  return { x: 36 + (index % 3) * 212, y: 36 + Math.floor(index / 3) * 118 };
}

export function WorkflowCanvas({ value, onChange, knowledgeBases }: Props) {
  const [nodes, setNodes] = useState<CanvasNode[]>(() => parseDefinition(value));
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }>>(() => {
    const map: Record<string, { x: number; y: number }> = {};
    parseDefinition(value).forEach((node, index) => { map[node.id] = layout(index); });
    return map;
  });
  const [selectedId, setSelectedId] = useState<string>("");
  const [connectSource, setConnectSource] = useState<string>("");
  const [dragging, setDragging] = useState<{ id: string; dx: number; dy: number } | null>(null);
  const [error, setError] = useState("");
  const lastEmitted = useRef(value);

  // 外部（例如切换样板）重置定义时，画布跟着重建。
  useEffect(() => {
    if (value === lastEmitted.current) return;
    try {
      const parsed = parseDefinition(value);
      setNodes(parsed);
      const map: Record<string, { x: number; y: number }> = {};
      parsed.forEach((node, index) => { map[node.id] = layout(index); });
      setPositions(map);
      lastEmitted.current = value;
    } catch {
      setError("定义不是合法 JSON，画布无法渲染");
    }
  }, [value]);

  const selected = nodes.find((node) => node.id === selectedId) ?? null;

  function commit(next: CanvasNode[]) {
    const problem = validate(next);
    setError(problem);
    setNodes(next);
    const text = serialise(next);
    lastEmitted.current = text;
    onChange(text);
  }

  function addNode(type: NodeType) {
    const existing = new Set(nodes.map((node) => node.id));
    let index = nodes.length + 1;
    while (existing.has(`${type.toLowerCase()}_${index}`)) index += 1;
    const id = `${type.toLowerCase()}_${index}`;
    const node: CanvasNode = { id, type, data: defaultData(type, knowledgeBases), depends_on: [] };
    setPositions((previous) => ({ ...previous, [id]: layout(nodes.length) }));
    commit([...nodes, node]);
    setSelectedId(id);
  }

  function patchNode(id: string, patch: Partial<CanvasNode>) {
    commit(nodes.map((node) => (node.id === id ? { ...node, ...patch } : node)));
  }

  function removeNode(id: string) {
    commit(nodes
      .filter((node) => node.id !== id)
      .map((node) => ({
        ...node,
        depends_on: node.depends_on.filter((dep) => dep !== id),
        condition: node.condition && node.condition.source !== id ? node.condition : undefined,
      })));
    if (selectedId === id) setSelectedId("");
  }

  function connect(targetId: string) {
    if (!connectSource || connectSource === targetId) return;
    const target = nodes.find((node) => node.id === targetId);
    if (!target) return;
    if (!target.depends_on.includes(connectSource)) {
      patchNode(targetId, { depends_on: [...target.depends_on, connectSource] });
    }
    setConnectSource("");
  }

  function startDrag(event: ReactPointerEvent<HTMLDivElement>, id: string) {
    if (connectSource) {
      connect(id);
      return;
    }
    const position = positions[id] ?? { x: 0, y: 0 };
    setSelectedId(id);
    setDragging({ id, dx: event.clientX - position.x, dy: event.clientY - position.y });
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: ReactPointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    setPositions((previous) => ({
      ...previous,
      [dragging.id]: { x: Math.max(4, event.clientX - dragging.dx), y: Math.max(4, event.clientY - dragging.dy) },
    }));
  }

  function edgePath(from: { x: number; y: number }, to: { x: number; y: number }): string {
    const x1 = from.x + NODE_WIDTH;
    const y1 = from.y + NODE_HEIGHT / 2;
    const x2 = to.x;
    const y2 = to.y + NODE_HEIGHT / 2;
    const mid = Math.max(24, Math.abs(x2 - x1) / 2);
    return `M${x1},${y1} C${x1 + mid},${y1} ${x2 - mid},${y2} ${x2},${y2}`;
  }

  return (
    <div className="wf-editor">
      <div className="wf-palette">
        {(Object.keys(NODE_LABELS) as NodeType[]).map((type) => (
          <button key={type} type="button" className="button subtle" onClick={() => addNode(type)}>
            <Icon name="plus" size={13} />
            {NODE_LABELS[type]}
          </button>
        ))}
        {connectSource && (
          <button type="button" className="button primary" onClick={() => setConnectSource("")}>
            取消连线（点击目标节点）
          </button>
        )}
      </div>

      <div
        className="wf-canvas"
        onPointerMove={moveDrag}
        onPointerUp={() => setDragging(null)}
        onPointerLeave={() => setDragging(null)}
      >
        <svg className="wf-edges" aria-hidden="true">
          {nodes.flatMap((node) => node.depends_on.map((dep) => {
            const from = positions[dep];
            const to = positions[node.id];
            return from && to ? <path key={`${dep}-${node.id}`} d={edgePath(from, to)} /> : null;
          }))}
        </svg>
        {nodes.map((node) => {
          const position = positions[node.id] ?? { x: 0, y: 0 };
          return (
            <div
              key={node.id}
              className={`wf-node wf-node-${node.type.toLowerCase()} ${selectedId === node.id ? "selected" : ""}`}
              style={{ left: position.x, top: position.y, width: NODE_WIDTH, minHeight: NODE_HEIGHT }}
              onPointerDown={(event) => startDrag(event, node.id)}
            >
              <span className="wf-node-type">{NODE_LABELS[node.type]}</span>
              <strong>{node.id}</strong>
              <small>{node.depends_on.length > 0 ? `依赖 ${node.depends_on.join("、")}` : "起始节点"}</small>
            </div>
          );
        })}
        {nodes.length === 0 && <p className="wf-empty">从上方添加第一个节点</p>}
      </div>

      {error && <p className="wf-error">{error}</p>}

      {selected && (
        <div className="wf-inspector">
          <div className="wf-inspector-head">
            <strong>节点 {selected.id}</strong>
            <div className="wf-inspector-actions">
              <button className="button subtle" type="button" onClick={() => setConnectSource(selected.id)}>
                添加依赖
              </button>
              <button className="button subtle" type="button" onClick={() => removeNode(selected.id)}>
                删除
              </button>
            </div>
          </div>

          <label>
            节点 id
            <input
              value={selected.id}
              onChange={(event) => {
                const nextId = event.target.value.trim();
                if (!nextId || nodes.some((node) => node.id === nextId)) return;
                const next = nodes.map((node) => ({
                  ...node,
                  id: node.id === selected.id ? nextId : node.id,
                  depends_on: node.depends_on.map((dep) => (dep === selected.id ? nextId : dep)),
                  condition: node.condition?.source === selected.id
                    ? { ...node.condition, source: nextId }
                    : node.condition,
                }));
                setPositions((previous) => ({ ...previous, [nextId]: previous[selected.id] ?? { x: 40, y: 40 } }));
                setSelectedId(nextId);
                commit(next);
              }}
            />
          </label>

          <label>
            类型
            <select
              value={selected.type}
              onChange={(event) => {
                const type = event.target.value as NodeType;
                patchNode(selected.id, { type, data: defaultData(type, knowledgeBases) });
              }}
            >
              {(Object.keys(NODE_LABELS) as NodeType[]).map((type) => (
                <option key={type} value={type}>{NODE_LABELS[type]}</option>
              ))}
            </select>
          </label>

          {selected.type === "DATA_SET" && (
            <label>
              值
              <input
                value={String(selected.data.value ?? "")}
                onChange={(event) => {
                  const raw = event.target.value;
                  const parsed = raw !== "" && !Number.isNaN(Number(raw)) ? Number(raw) : raw;
                  patchNode(selected.id, { data: { ...selected.data, value: parsed } });
                }}
              />
            </label>
          )}

          {selected.type === "AGENT_QUERY" && (
            <>
              <label>
                知识库
                <select
                  value={String(selected.data.knowledge_base_id ?? "")}
                  onChange={(event) => patchNode(selected.id, { data: { ...selected.data, knowledge_base_id: event.target.value } })}
                >
                  <option value="">请选择</option>
                  {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
                </select>
              </label>
              <label>
                问题
                <textarea
                  rows={3}
                  value={String(selected.data.question ?? "")}
                  onChange={(event) => patchNode(selected.id, { data: { ...selected.data, question: event.target.value } })}
                />
              </label>
              <label>
                片段数
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={Number(selected.data.limit ?? 5)}
                  onChange={(event) => patchNode(selected.id, { data: { ...selected.data, limit: Number(event.target.value) } })}
                />
              </label>
            </>
          )}

          <div className="wf-deps">
            <span>依赖：</span>
            {selected.depends_on.length === 0 && <small>无</small>}
            {selected.depends_on.map((dep) => (
              <button
                key={dep}
                type="button"
                className="chip"
                title="移除依赖"
                onClick={() => patchNode(selected.id, { depends_on: selected.depends_on.filter((item) => item !== dep) })}
              >
                {dep} ×
              </button>
            ))}
          </div>

          {selected.depends_on.length > 0 && (
            <label>
              执行条件
              <span className="wf-inline">
                <select
                  value={selected.condition?.source ?? ""}
                  onChange={(event) => patchNode(selected.id, {
                    condition: event.target.value
                      ? { source: event.target.value, operator: selected.condition?.operator ?? "truthy" }
                      : undefined,
                  })}
                >
                  <option value="">无条件</option>
                  {selected.depends_on.map((dep) => <option key={dep} value={dep}>{dep} 的结果</option>)}
                </select>
                <select
                  value={selected.condition?.operator ?? "truthy"}
                  disabled={!selected.condition?.source}
                  onChange={(event) => patchNode(selected.id, {
                    condition: {
                      source: selected.condition?.source ?? "",
                      operator: event.target.value as "equals" | "not_equals" | "truthy",
                      value: selected.condition?.value,
                    },
                  })}
                >
                  <option value="truthy">为真</option>
                  <option value="equals">等于</option>
                  <option value="not_equals">不等于</option>
                </select>
                {selected.condition?.source && selected.condition.operator !== "truthy" && (
                  <input
                    placeholder="比较值"
                    value={String(selected.condition.value ?? "")}
                    onChange={(event) => patchNode(selected.id, {
                      condition: {
                        source: selected.condition?.source ?? "",
                        operator: (selected.condition?.operator ?? "equals") as "equals" | "not_equals",
                        value: event.target.value,
                      },
                    })}
                  />
                )}
              </span>
            </label>
          )}

          <div className="wf-limits">
            <label>
              重试次数
              <input
                type="number"
                min={1}
                max={8}
                value={selected.retry?.max_attempts ?? 1}
                onChange={(event) => patchNode(selected.id, { retry: { max_attempts: Number(event.target.value) } })}
              />
            </label>
            <label>
              超时（秒）
              <input
                type="number"
                min={1}
                max={3600}
                value={selected.timeout_seconds ?? 30}
                onChange={(event) => patchNode(selected.id, { timeout_seconds: Number(event.target.value) })}
              />
            </label>
          </div>
        </div>
      )}
    </div>
  );
}
