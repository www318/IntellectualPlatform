/** Cytoscape 画布：只渲染后端已授权的子图，点击节点/关系回传 id。 */
import cytoscape, { type Core, type ElementDefinition, type StylesheetStyle } from "cytoscape";
import { useEffect, useRef } from "react";

import { Button } from "../ui";
import type { GraphEdge, GraphNode } from "./types";

const NODE_PREFIX = "n:";
const EDGE_PREFIX = "e:";

export interface GraphHighlight {
  nodeIds: string[];
  edgeIds: string[];
}

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedId?: string | null;
  highlight?: GraphHighlight | null;
  onSelectNode: (id: string) => void;
  onSelectEdge: (id: string) => void;
}

function token(style: CSSStyleDeclaration, name: string, fallback: string): string {
  return style.getPropertyValue(name).trim() || fallback;
}

export function GraphCanvas({
  nodes, edges, selectedId, highlight, onSelectNode, onSelectEdge,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cyRef = useRef<Core | null>(null);
  const handlers = useRef({ onSelectNode, onSelectEdge });
  handlers.current = { onSelectNode, onSelectEdge };

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const computed = getComputedStyle(container);
    const palette = [
      token(computed, "--ipx-data-1", "#2563eb"),
      token(computed, "--ipx-data-2", "#0e9384"),
      token(computed, "--ipx-data-3", "#b54708"),
      token(computed, "--ipx-data-4", "#475467"),
    ];
    const ink = token(computed, "--ipx-ink", "#101828");
    const surface = token(computed, "--ipx-surface", "#ffffff");
    const line = token(computed, "--ipx-line-strong", "#d0d5dd");
    const brand = token(computed, "--ipx-brand", "#2563eb");
    const warn = token(computed, "--ipx-warn", "#b54708");
    const muted = token(computed, "--ipx-muted", "#667085");

    const typeIndex = new Map<string, number>();
    for (const node of nodes) {
      if (!typeIndex.has(node.type)) typeIndex.set(node.type, typeIndex.size);
    }
    const elements: ElementDefinition[] = [
      ...nodes.map((node) => ({
        data: {
          id: `${NODE_PREFIX}${node.id}`,
          label: node.label,
          type: node.type,
          color: palette[(typeIndex.get(node.type) ?? 0) % palette.length],
        },
      })),
      ...edges.map((edge) => ({
        data: {
          id: `${EDGE_PREFIX}${edge.id}`,
          source: `${NODE_PREFIX}${edge.source}`,
          target: `${NODE_PREFIX}${edge.target}`,
          label: edge.type,
        },
      })),
    ];
    const stylesheet: StylesheetStyle[] = [
      {
        selector: "node",
        style: {
          "background-color": "data(color)",
          width: 26,
          height: 26,
          "border-width": 2,
          "border-color": surface,
          label: "data(label)",
          color: ink,
          "font-size": 11,
          "text-valign": "bottom",
          "text-margin-y": 5,
          "text-wrap": "ellipsis",
          "text-max-width": "120px",
        },
      },
      {
        selector: "node:selected",
        style: { "border-color": brand, "border-width": 3 },
      },
      {
        selector: "node.kg-path",
        style: { "border-color": warn, "border-width": 4, "overlay-color": warn, "overlay-opacity": 0.12 },
      },
      {
        selector: "node.kg-dim",
        style: { opacity: 0.25 },
      },
      {
        selector: "edge",
        style: {
          width: 1.4,
          "line-color": line,
          "target-arrow-color": line,
          "target-arrow-shape": "triangle",
          "arrow-scale": 0.8,
          "curve-style": "bezier",
          label: "data(label)",
          color: muted,
          "font-size": 9,
          "text-rotation": "autorotate",
          "text-background-color": surface,
          "text-background-opacity": 0.85,
          "text-background-padding": "2px",
        },
      },
      {
        selector: "edge:selected",
        style: { "line-color": brand, "target-arrow-color": brand, width: 2.4 },
      },
      {
        selector: "edge.kg-path",
        style: { "line-color": warn, "target-arrow-color": warn, width: 3 },
      },
      {
        selector: "edge.kg-dim",
        style: { opacity: 0.15 },
      },
    ];
    const instance = cytoscape({
      container,
      elements,
      style: stylesheet,
      wheelSensitivity: 0.2,
      layout: {
        name: "cose",
        animate: false,
        fit: true,
        padding: 36,
        nodeRepulsion: 9000,
        idealEdgeLength: 96,
      },
    });
    instance.on("tap", "node", (event) => {
      handlers.current.onSelectNode(String(event.target.id()).slice(NODE_PREFIX.length));
    });
    instance.on("tap", "edge", (event) => {
      handlers.current.onSelectEdge(String(event.target.id()).slice(EDGE_PREFIX.length));
    });
    cyRef.current = instance;
    return () => {
      instance.destroy();
      cyRef.current = null;
    };
  }, [nodes, edges]);

  useEffect(() => {
    const instance = cyRef.current;
    if (!instance) return;
    instance.elements().removeClass("kg-path kg-dim");
    instance.nodes().forEach((node) => {
      if (String(node.id()) === `${NODE_PREFIX}${selectedId}`) node.select();
      else node.unselect();
    });
    if (!highlight) return;
    const wantedNodes = new Set(highlight.nodeIds.map((id) => `${NODE_PREFIX}${id}`));
    const wantedEdges = new Set(highlight.edgeIds.map((id) => `${EDGE_PREFIX}${id}`));
    if (wantedNodes.size === 0 && wantedEdges.size === 0) return;
    instance.nodes().forEach((node) => {
      node.addClass(wantedNodes.has(String(node.id())) ? "kg-path" : "kg-dim");
    });
    instance.edges().forEach((edge) => {
      edge.addClass(wantedEdges.has(String(edge.id())) ? "kg-path" : "kg-dim");
    });
  }, [highlight, selectedId, nodes, edges]);

  function zoom(factor: number) {
    const instance = cyRef.current;
    if (!instance) return;
    instance.zoom({ level: instance.zoom() * factor, renderedPosition: { x: instance.width() / 2, y: instance.height() / 2 } });
  }

  return (
    <div className="kg-canvas">
      <div className="kg-canvas-tools">
        <Button size="sm" onClick={() => cyRef.current?.fit(undefined, 36)}>适应</Button>
        <Button size="sm" onClick={() => zoom(1.25)}>放大</Button>
        <Button size="sm" onClick={() => zoom(0.8)}>缩小</Button>
        <span className="kg-canvas-count">{nodes.length} 节点 · {edges.length} 边</span>
      </div>
      <div
        className="kg-canvas-stage"
        ref={containerRef}
        role="img"
        aria-label={`知识图谱画布：${nodes.length} 个节点、${edges.length} 条边。键盘用户请使用左侧实体列表浏览。`}
      />
      {nodes.length === 0 && (
        <div className="kg-canvas-empty">
          <strong>没有可显示的节点</strong>
          <p>选择左侧实体，或调整类型过滤条件。</p>
        </div>
      )}
    </div>
  );
}
