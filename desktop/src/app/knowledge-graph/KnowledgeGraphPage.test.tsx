// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { GraphOverview } from "./types";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { roles: ["admin"] } }),
}));

vi.mock("./GraphCanvas", () => ({
  GraphCanvas: () => <div data-testid="graph-canvas" />,
}));

const overview: GraphOverview = {
  entities: { total: 0, by_type: [] },
  relationships: { total: 0, by_type: [] },
  documents: { evidence_sources: 0 },
  builds: {},
  ontologies: { active: 0 },
  limits: { max_depth: 4, max_nodes: 50, max_edges: 100, max_paths: 5 },
};

vi.mock("./api", () => ({
  loadOverview: vi.fn().mockResolvedValue(overview),
  searchEntities: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 }),
  loadEntity: vi.fn(),
  loadNeighbors: vi.fn(),
  loadSubgraph: vi.fn(),
  loadRelationship: vi.fn(),
  findPaths: vi.fn(),
  loadBuilds: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 }),
  loadAudit: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 }),
  loadOntologies: vi.fn().mockResolvedValue({ ontologies: [] }),
  loadOntology: vi.fn(),
  createOntology: vi.fn(),
  activateOntology: vi.fn(),
  retireOntology: vi.fn(),
  diffOntology: vi.fn(),
  loadMergeCandidates: vi.fn().mockResolvedValue({ candidates: [] }),
  loadMergeEvents: vi.fn().mockResolvedValue({ events: [] }),
  refreshMergeCandidates: vi.fn(),
  decideMergeCandidate: vi.fn(),
  createMerge: vi.fn(),
  undoMerge: vi.fn(),
  loadEntityAliases: vi.fn(),
  addEntityAlias: vi.fn(),
  removeEntityAlias: vi.fn(),
  reviewRelationshipEvidence: vi.fn(),
}));

const { KnowledgeGraphPage } = await import("./KnowledgeGraphPage");

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("KnowledgeGraphPage 页签", () => {
  it("使用共享 Tabs 语义，管理员可见 5 个视图并可用方向键切换", async () => {
    render(<KnowledgeGraphPage />);

    const tablist = await screen.findByRole("tablist", { name: "图谱视图" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs).toHaveLength(5);
    expect(tablist.contains(tabs[0])).toBe(true);
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[1].getAttribute("tabindex")).toBe("-1");

    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(within(tablist).getAllByRole("tab")[1].getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(within(tablist).getAllByRole("tab")[1]);
  });
});
