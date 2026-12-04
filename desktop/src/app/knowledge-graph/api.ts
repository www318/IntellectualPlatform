/** KG-07 Graph Query API 客户端。所有过滤都在后端完成，前端只组合参数。 */
import { client } from "../api";
import type {
  GraphAuditPage,
  EntityAlias,
  MergeCandidate,
  MergeEvent,
  OntologyDetail,
  OntologyDiff,
  OntologyRecord,
  OntologySummary,
  GraphBuildPage,
  GraphEntityDetail,
  GraphEntityPage,
  GraphNeighborPage,
  GraphOverview,
  GraphPathResult,
  GraphRelationship,
  GraphSubgraph,
} from "./types";

function query(params: Record<string, string | number | undefined | string[]>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) search.append(key, item);
    } else {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function loadOverview(): Promise<GraphOverview> {
  return client.request<GraphOverview>("/knowledge-graph/overview");
}

export function searchEntities(
  options: { query?: string; types?: string[]; limit?: number; offset?: number } = {},
): Promise<GraphEntityPage> {
  return client.request<GraphEntityPage>(
    `/knowledge-graph/entities${query({
      q: options.query,
      entity_type: options.types,
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
    })}`,
  );
}

export function loadEntity(entityId: string): Promise<GraphEntityDetail> {
  return client.request<GraphEntityDetail>(
    `/knowledge-graph/entities/${encodeURIComponent(entityId)}`,
  );
}

export function loadNeighbors(
  entityId: string,
  options: { relationTypes?: string[]; limit?: number } = {},
): Promise<GraphNeighborPage> {
  return client.request<GraphNeighborPage>(
    `/knowledge-graph/entities/${encodeURIComponent(entityId)}/neighbors${query({
      relation_type: options.relationTypes,
      limit: options.limit ?? 100,
    })}`,
  );
}

export function loadRelationship(relationshipId: string): Promise<GraphRelationship> {
  return client.request<GraphRelationship>(
    `/knowledge-graph/relationships/${encodeURIComponent(relationshipId)}`,
  );
}

export function loadSubgraph(options: {
  center: string;
  depth?: number;
  nodeLimit?: number;
  edgeLimit?: number;
  entityTypes?: string[];
  relationTypes?: string[];
}): Promise<GraphSubgraph> {
  return client.request<GraphSubgraph>(
    `/knowledge-graph/subgraph${query({
      center: options.center,
      depth: options.depth ?? 2,
      node_limit: options.nodeLimit ?? 120,
      edge_limit: options.edgeLimit ?? 240,
      entity_type: options.entityTypes,
      relation_type: options.relationTypes,
    })}`,
  );
}

export function findPaths(
  from: string,
  to: string,
  options: { maxDepth?: number; maxPaths?: number; relationTypes?: string[] } = {},
): Promise<GraphPathResult> {
  return client.request<GraphPathResult>(
    `/knowledge-graph/paths${query({
      from,
      to,
      max_depth: options.maxDepth ?? 4,
      max_paths: options.maxPaths ?? 5,
      relation_type: options.relationTypes,
    })}`,
  );
}

export function loadBuilds(
  options: { status?: string; limit?: number } = {},
): Promise<GraphBuildPage> {
  return client.request<GraphBuildPage>(
    `/knowledge-graph/builds${query({
      status: options.status ?? "ALL",
      limit: options.limit ?? 50,
    })}`,
  );
}

export function loadAudit(options: { action?: string; limit?: number } = {}): Promise<GraphAuditPage> {
  return client.request<GraphAuditPage>(
    `/knowledge-graph/audit${query({
      action: options.action,
      limit: options.limit ?? 50,
    })}`,
  );
}

export function loadOntologies(): Promise<{ ontologies: OntologySummary[] }> {
  return client.request("/knowledge-graph/ontologies");
}

export function loadOntology(name: string): Promise<OntologyDetail> {
  return client.request(`/knowledge-graph/ontologies/${encodeURIComponent(name)}`);
}

export function createOntology(body: {
  name: string;
  schema: Record<string, unknown>;
  activate?: boolean;
  reason?: string;
}): Promise<OntologyRecord> {
  return client.request("/knowledge-graph/ontologies", { method: "POST", body });
}

export function activateOntology(name: string, version: number, reason: string): Promise<unknown> {
  return client.request(
    `/knowledge-graph/ontologies/${encodeURIComponent(name)}/versions/${version}/activate`,
    { method: "POST", body: { reason } },
  );
}

export function retireOntology(name: string, version: number, reason: string): Promise<unknown> {
  return client.request(
    `/knowledge-graph/ontologies/${encodeURIComponent(name)}/versions/${version}/retire`,
    { method: "POST", body: { reason } },
  );
}

export function diffOntology(name: string, from: number, to: number): Promise<OntologyDiff> {
  return client.request(
    `/knowledge-graph/ontologies/${encodeURIComponent(name)}/diff?from=${from}&to=${to}`,
  );
}

export function loadMergeCandidates(
  status = "PENDING",
): Promise<{ candidates: MergeCandidate[] }> {
  return client.request(`/knowledge-graph/governance/merge-candidates?status=${status}&limit=100`);
}

export function refreshMergeCandidates(limit = 50): Promise<{ candidates: MergeCandidate[] }> {
  return client.request("/knowledge-graph/governance/merge-candidates/refresh", {
    method: "POST",
    body: { limit },
  });
}

export function decideMergeCandidate(
  candidateId: string, approve: boolean, reason: string,
): Promise<unknown> {
  return client.request(
    `/knowledge-graph/governance/merge-candidates/${encodeURIComponent(candidateId)}/` +
      (approve ? "approve" : "reject"),
    { method: "POST", body: { reason } },
  );
}

export function createMerge(
  targetEntityId: string, sourceEntityId: string, reason: string,
): Promise<unknown> {
  return client.request("/knowledge-graph/governance/merges", {
    method: "POST",
    body: { target_entity_id: targetEntityId, source_entity_id: sourceEntityId, reason },
  });
}

export function loadMergeEvents(): Promise<{ events: MergeEvent[] }> {
  return client.request("/knowledge-graph/governance/merges?limit=100");
}

export function undoMerge(mergeEventId: string, reason: string): Promise<unknown> {
  return client.request(
    `/knowledge-graph/governance/merges/${encodeURIComponent(mergeEventId)}/undo`,
    { method: "POST", body: { reason } },
  );
}

export function loadEntityAliases(entityId: string): Promise<{ aliases: EntityAlias[] }> {
  return client.request(`/knowledge-graph/entities/${encodeURIComponent(entityId)}/aliases`);
}

export function addEntityAlias(
  entityId: string,
  body: { alias: string; source_document_id?: string; reason?: string },
): Promise<unknown> {
  return client.request(`/knowledge-graph/entities/${encodeURIComponent(entityId)}/aliases`, {
    method: "POST",
    body,
  });
}

export function removeEntityAlias(entityId: string, alias: string): Promise<unknown> {
  return client.request(
    `/knowledge-graph/entities/${encodeURIComponent(entityId)}/aliases?alias=${encodeURIComponent(alias)}`,
    { method: "DELETE" },
  );
}

export function reviewRelationshipEvidence(
  relationshipId: string,
  body: { evidence_id: string; action: "approve" | "retract"; reason?: string },
): Promise<{ evidence_status: string; relationship_status: string }> {
  return client.request(
    `/knowledge-graph/relationships/${encodeURIComponent(relationshipId)}/review`,
    { method: "POST", body },
  );
}
