/** 能力中心 API：统一技能与工具的有效能力视图。 */
import { client } from "./api";

export type CapabilityStatus = "available" | "requires_approval" | "unavailable";
export type CapabilitySource = "skill" | "builtin" | "remote_mcp" | "device";
export type CapabilityLocation = "server" | "desktop";
export type SkillMode = "auto" | "explicit" | "off";

export interface CapabilityReason {
  code: string;
  message: string;
}

export interface CapabilityItem {
  id: string;
  kind: "skill" | "tool";
  name: string;
  description: string;
  source: CapabilitySource;
  location: CapabilityLocation;
  status: CapabilityStatus;
  reasons: CapabilityReason[];
  requires_approval: boolean;
  version?: number | string;
  enabled?: boolean;
  scope?: string;
  risk_level?: string;
  transport?: string;
  server_id?: string | null;
  remote_name?: string;
  endpoint_url?: string;
  binding_count?: number;
  input_schema?: Record<string, unknown>;
  status_detail?: string;
  content_digest?: string;
  truncated?: boolean;
}

export interface SelectedSkill {
  id: string;
  name: string;
  version: number;
  content_digest: string;
  body: string;
  truncated: boolean;
  scope: string;
}

export interface SkillResolution {
  enabled: boolean;
  mode: SkillMode;
  limit: number;
  items: CapabilityItem[];
  selected: string[];
  selected_skills: SelectedSkill[];
  reasons: CapabilityReason[];
}

export interface CapabilitiesResponse {
  skills: SkillResolution;
  tools: CapabilityItem[];
  summary: {
    available: number;
    requires_approval: number;
    unavailable: number;
    skills_selected: number;
  };
  generated_at: string;
}

export interface CapabilityResolveInput {
  agent_id?: string | null;
  question?: string;
  skill_selection: {
    mode: SkillMode;
    skill_ids: string[];
    skill_versions: Record<string, number>;
    limit: number;
  };
}

export async function fetchCapabilities(agentId?: string | null): Promise<CapabilitiesResponse> {
  const query = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : "";
  return client.request<CapabilitiesResponse>(`/capabilities${query}`);
}

export async function resolveCapabilities(input: CapabilityResolveInput): Promise<CapabilitiesResponse> {
  return client.request<CapabilitiesResponse>("/capabilities/resolve", {
    method: "POST",
    body: input,
  });
}
