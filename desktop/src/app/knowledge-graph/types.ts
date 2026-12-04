/** KG-07 Graph Query API 的响应契约（与 services/api/graph_query.py 对齐）。 */

export interface GraphTypeCount {
  type: string;
  count: number;
}

export interface GraphOverview {
  entities: { total: number; by_type: GraphTypeCount[] };
  relationships: { total: number; by_type: GraphTypeCount[] };
  documents: { evidence_sources: number };
  builds: Record<string, number>;
  ontologies: { active: number };
  limits: { max_depth: number; max_nodes: number; max_edges: number; max_paths: number };
}

export interface GraphNode {
  id: string;
  type: string;
  label: string;
  status: string;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  status: string;
  confidence: number;
  weight: number;
  valid_from?: string | null;
  valid_to?: string | null;
}

export interface GraphEntitySummary {
  id: string;
  name: string;
  entity_type: string;
  description: string;
  status: string;
  properties: Record<string, unknown>;
  version: number;
  ontology_version: number;
  aliases: string[];
  created_at?: string | null;
  updated_at?: string | null;
}

export interface GraphSource {
  document_id: string;
  filename: string;
}

export interface GraphEntityDetail extends Omit<GraphEntitySummary, "aliases"> {
  aliases: string[];
  merged_into_id?: string | null;
  sources: GraphSource[];
  source_count: number;
  relationship_count: number;
}

export interface GraphEntityPage {
  items: GraphEntitySummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface GraphNeighbor {
  direction: "in" | "out";
  relationship: GraphEdge;
  node: GraphNode;
}

export interface GraphNeighborPage {
  items: GraphNeighbor[];
  total: number;
  limit: number;
  offset: number;
  truncated: boolean;
}

export interface GraphSubgraph {
  center: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated: boolean;
  timed_out: boolean;
  visited_depth: number;
  limits: { depth: number; nodes: number; edges: number };
}

export interface GraphEvidence {
  id: string;
  relation_id: string;
  document_id: string;
  source_type: string;
  chunk_id?: string | null;
  excerpt: string;
  page_start?: number | null;
  page_end?: number | null;
  confidence: number;
  status: string;
  document?: { id: string; filename: string; version: number } | null;
  created_at?: string | null;
}

export interface GraphRelationship {
  id: string;
  type: string;
  status: string;
  confidence: number;
  weight: number;
  properties: Record<string, unknown>;
  ontology_version: number;
  version: number;
  valid_from?: string | null;
  valid_to?: string | null;
  tx_from?: string | null;
  tx_to?: string | null;
  source: GraphNode;
  target: GraphNode;
  evidence: GraphEvidence[];
  created_at?: string | null;
}

export interface GraphPath {
  nodes: GraphNode[];
  edges: GraphEdge[];
  length: number;
}

export interface GraphPathResult {
  source: string;
  target: string;
  paths: GraphPath[];
  truncated: boolean;
  timed_out: boolean;
  limits: { max_depth: number; max_paths: number };
}

export interface GraphBuildJob {
  id: string;
  document_id: string;
  document_version: number | null;
  ontology_version: number;
  status: string;
  processed_count: number;
  error_count: number;
  last_error: string;
  created_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface GraphBuildPage {
  items: GraphBuildJob[];
  total: number;
  limit: number;
  offset: number;
}

export interface GraphAuditEntry {
  id: string;
  action: string;
  target_type: string;
  target_id: string;
  actor_id: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  reason: string;
  created_at?: string | null;
}

export interface GraphAuditPage {
  items: GraphAuditEntry[];
  total: number;
  limit: number;
  offset: number;
}

export interface OntologyRecord {
  id: string;
  tenant_id: string;
  name: string;
  version: number;
  schema: Record<string, unknown>;
  status: "DRAFT" | "ACTIVE" | "RETIRED";
  created_by: string | null;
  created_at: string | null;
}

export interface OntologySummary {
  name: string;
  latest_version: number;
  active_version: number | null;
  versions: number;
  entity_types: number;
  relation_types: number;
  updated_at: string | null;
}

export interface OntologyDetail {
  name: string;
  active_version: number | null;
  latest_version: number;
  versions: OntologyRecord[];
}

export interface OntologyDiff {
  name: string;
  from_version: number;
  to_version: number;
  before_status: string;
  after_status: string;
  diff: Record<string, unknown>;
}

export interface MergeCandidate {
  id: string;
  source_entity_id: string;
  target_entity_id: string;
  source_name: string;
  target_name: string;
  score: number;
  reason: string;
  status: string;
  created_at: string | null;
}

export interface MergeEvent {
  id: string;
  action: string;
  source_entity_id: string;
  target_entity_id: string;
  source_name: string;
  target_name: string;
  merge_event_id: string | null;
  actor_id: string | null;
  reason: string;
  undone_at: string | null;
  created_at: string | null;
}

export interface EntityAlias {
  alias: string;
  normalized_alias: string;
  status: string;
  source: string;
  confidence: number;
  documents: { document_id: string; filename: string }[];
  updated_at: string | null;
}
