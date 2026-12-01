import { useEffect, useMemo, useRef, useState } from "react";

import type { KnowledgeGraph as KnowledgeGraphData, KnowledgeGraphNode } from "../types";

interface Position {
  x: number;
  y: number;
}

/** 同心圆初始布局：中心文档居中，实体靠内圈，文档邻居靠外圈。 */
function initialLayout(nodes: KnowledgeGraphNode[], cx: number, cy: number): Map<string, Position> {
  const positions = new Map<string, Position>();
  const central = nodes.find((node) => node.central) ?? nodes[0];
  if (!central) return positions;
  positions.set(central.id, { x: cx, y: cy });

  const rest = nodes.filter((node) => node.id !== central.id);
  const entities = rest.filter((node) => node.kind === "entity");
  const documents = rest.filter((node) => node.kind === "document");

  const place = (items: KnowledgeGraphNode[], radius: number) => {
    const count = items.length;
    items.forEach((item, index) => {
      const angle = count === 1 ? -Math.PI / 2 : -Math.PI / 2 + (index / count) * Math.PI * 2;
      positions.set(item.id, { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) });
    });
  };

  place(entities, 96);
  place(documents, 182);
  return positions;
}

export function KnowledgeGraph({ graph, onSelectDocument }: {
  graph: KnowledgeGraphData;
  onSelectDocument?: (node: KnowledgeGraphNode) => void;
}) {
  const width = 540;
  const height = 360;
  const cx = width / 2;
  const cy = height / 2;
  const initial = useMemo(() => initialLayout(graph.nodes, cx, cy), [graph, cx, cy]);
  const centerId = graph.nodes.find((node) => node.central)?.id;
  const storageKey = centerId ? `ipx.kg.positions.${centerId}` : "";
  const [positions, setPositions] = useState<Map<string, Position>>(initial);
  const positionsRef = useRef(positions);
  const [dragging, setDragging] = useState<{ id: string; dx: number; dy: number } | null>(null);
  const dragMoved = useRef(false);

  // 加载记忆的布局（graph 变化时）
  useEffect(() => {
    const next = new Map(initial);
    if (storageKey) {
      try {
        const saved = JSON.parse(localStorage.getItem(storageKey) ?? "null") as Record<string, Position> | null;
        if (saved && typeof saved === "object") {
          for (const [id, pos] of Object.entries(saved)) {
            if (next.has(id) && pos && typeof pos.x === "number" && typeof pos.y === "number") {
              next.set(id, { x: pos.x, y: pos.y });
            }
          }
        }
      } catch {
        /* 忽略损坏的缓存 */
      }
    }
    positionsRef.current = next;
    setPositions(next);
  }, [initial, storageKey]);

  function startDrag(event: React.PointerEvent<HTMLDivElement>, id: string) {
    if (event.button !== 0) return;
    const pos = positionsRef.current.get(id) ?? { x: cx, y: cy };
    dragMoved.current = false;
    setDragging({ id, dx: event.clientX - pos.x, dy: event.clientY - pos.y });
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: React.PointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    const next = { x: event.clientX - dragging.dx, y: event.clientY - dragging.dy };
    const prev = positionsRef.current.get(dragging.id);
    if (prev && (Math.abs(next.x - prev.x) > 3 || Math.abs(next.y - prev.y) > 3)) {
      dragMoved.current = true;
    }
    setPositions((before) => {
      const updated = new Map(before);
      updated.set(dragging.id, next);
      positionsRef.current = updated;
      return updated;
    });
  }

  function endDrag() {
    setDragging(null);
    if (storageKey) {
      try {
        localStorage.setItem(storageKey, JSON.stringify(Object.fromEntries(positionsRef.current)));
      } catch {
        /* 忽略写入失败 */
      }
    }
  }

  function handleNodeClick(node: KnowledgeGraphNode) {
    if (node.kind !== "document") return;
    if (dragMoved.current) {
      dragMoved.current = false;
      return;
    }
    onSelectDocument?.(node);
  }

  return (
    <div
      className="kg"
      style={{ width, height }}
      onPointerMove={moveDrag}
      onPointerUp={endDrag}
      onPointerLeave={endDrag}
    >
      <svg className="kg-edges" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
        {graph.edges.map((edge, index) => {
          const source = positions.get(edge.source);
          const target = positions.get(edge.target);
          if (!source || !target) return null;
          const midX = (source.x + target.x) / 2;
          const midY = (source.y + target.y) / 2;
          return (
            <g key={`${edge.source}-${edge.target}-${index}`}>
              <line
                x1={source.x} y1={source.y} x2={target.x} y2={target.y}
                className={`kg-edge ${edge.kind}`}
              />
              {edge.kind === "document" && (
                <text x={midX} y={midY - 5} className="kg-edge-label" textAnchor="middle">{edge.relation}</text>
              )}
            </g>
          );
        })}
      </svg>

      {graph.nodes.map((node) => {
        const pos = positions.get(node.id);
        if (!pos) return null;
        const title = node.kind === "entity"
          ? `${node.label}${node.type ? `（${node.type}）` : ""} · 实体`
          : `${node.label} · v${node.version ?? "?"}`;
        return (
          <div
            key={node.id}
            className={`kg-node ${node.kind}${node.central ? " central" : ""}`}
            style={{ left: pos.x, top: pos.y }}
            title={title}
            role={node.kind === "document" ? "button" : undefined}
            tabIndex={node.kind === "document" ? 0 : undefined}
            onPointerDown={(event) => startDrag(event, node.id)}
            onClick={() => handleNodeClick(node)}
            onKeyDown={(event) => {
              if (node.kind === "document" && (event.key === "Enter" || event.key === " ")) {
                event.preventDefault();
                onSelectDocument?.(node);
              }
            }}
          >
            <span className="kg-node-label">{node.label}</span>
          </div>
        );
      })}
    </div>
  );
}
