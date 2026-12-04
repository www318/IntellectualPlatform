/**
 * 通过 psql 向真实 PostgreSQL 播种 Change Review 数据。
 *
 * 以 `ipx` 超级用户连接（绕过 RLS），每行显式写 tenant_id，因此不会污染
 * 其他租户。清理时按 tenant 级联删除本次测试创建的全部记录。
 */
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";

const DATABASE_URL =
  process.env.IPX_E2E_DATABASE_URL ??
  "postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx";

function psql(sql: string): string {
  return execFileSync("psql", ["-v", "ON_ERROR_STOP=1", "-tAc", sql, DATABASE_URL], {
    encoding: "utf-8",
    stdio: ["ignore", "pipe", "pipe"],
  }).trim();
}

export interface SeededReview {
  sessionId: string;
  runId: string;
  decisionId: string;
  findingId: string;
  conflictId: string;
}

/** 场景：一个会话 / 一个 Run / 一个 PROPOSED 决策 / 两条证据 / 一个冲突组。 */
export function seedReview(tenantId: string): SeededReview {
  const digestId = randomUUID();
  const sessionId = randomUUID();
  const runId = randomUUID();
  const agentId = randomUUID();
  const findingId = randomUUID();
  const decisionId = randomUUID();
  const conflictId = randomUUID();
  const resolutionId = randomUUID();

  psql(`
    INSERT INTO change_digests(id,tenant_id,branch,signature,digest)
    VALUES ('${digestId}','${tenantId}','feature/e2e','sig-${digestId.slice(0, 8)}',
      jsonb_build_object('files', jsonb_build_array(jsonb_build_object(
        'path','src/auth.py',
        'diff', E'@@ -1,3 +1,3 @@\\n def auth(user):\\n-    old()\\n+    verify(user)\\n     return 1\\n'))));

    INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status)
    VALUES ('${sessionId}','${tenantId}','${digestId}','full','completed');

    INSERT INTO change_review_decision_runs(id,tenant_id,session_id,logical_execution_id,
      input_fingerprint,configuration_hash,context_snapshot,context_fingerprint,status)
    VALUES ('${runId}','${tenantId}','${sessionId}','logical-${runId.slice(0, 8)}',
      'input','config','{}'::jsonb,'${"a".repeat(64)}','SUCCEEDED');

    INSERT INTO change_review_agents(id,tenant_id,session_id,role,status,findings_count,
      prompt_tokens,completion_tokens,latency_ms,cost_usd,completed_at)
    VALUES ('${agentId}','${tenantId}','${sessionId}','security','succeeded',1,120,60,900,0.003,now());

    INSERT INTO change_review_findings(id,tenant_id,session_id,source_agent_id,finding_key,
      category,severity,title,description,file_path,start_line,end_line,quote,confidence,
      verification_status,reasoning,recommendation,status,evidence,raw_payload,version)
    VALUES ('${findingId}','${tenantId}','${sessionId}','${agentId}','key-e2e',
      'SECURITY','HIGH','Token signature is not verified','diff shows unverified token',
      'src/auth.py',3,3,'verify(user)',0.9,'EVIDENCE_VALID','r','fix','validated',
      '{}'::jsonb,'{}'::jsonb,1);

    INSERT INTO change_review_decisions(id,tenant_id,session_id,decision_run_id,finding_id,
      decision,severity,confidence,reasoning_summary,stage)
    VALUES ('${decisionId}','${tenantId}','${sessionId}','${runId}','${findingId}',
      'CONFIRMED','HIGH',0.9,'diff verified','PROPOSED');

    INSERT INTO change_review_decision_evidence(id,tenant_id,decision_id,file_path,start_line,
      end_line,quote,evidence_type,validation_status)
    VALUES
      ('${randomUUID()}','${tenantId}','${decisionId}','src/auth.py',3,3,'verify(user)','diff','VALID'),
      ('${randomUUID()}','${tenantId}','${decisionId}','src/auth.py',4,4,'return 1','diff','VALID');

    INSERT INTO change_review_conflict_groups(id,tenant_id,session_id,conflict_type,
      canonical_finding_id,status,resolution,resolution_reason)
    VALUES ('${conflictId}','${tenantId}','${sessionId}','severity_disagreement',
      '${findingId}','RESOLVED','severity_adopted','evidence supports HIGH');

    INSERT INTO change_review_conflict_members(id,tenant_id,conflict_group_id,finding_id,role)
    VALUES ('${randomUUID()}','${tenantId}','${conflictId}','${findingId}','security');

    INSERT INTO change_review_conflict_resolutions(id,tenant_id,session_id,decision_run_id,
      conflict_group_id,conflict_type,resolution,status,canonical_finding_id,rationale,
      evidence_snapshot,resolver_version,request_hash)
    VALUES ('${resolutionId}','${tenantId}','${sessionId}','${runId}','${conflictId}',
      'severity_disagreement','severity_adopted','RESOLVED','${findingId}',
      'evidence supports HIGH','[]'::jsonb,'v1','${randomUUID().replace(/-/g, "")}${randomUUID().replace(/-/g, "")}');

    INSERT INTO change_review_conflict_resolution_members(id,tenant_id,resolution_id,finding_id,
      suggested_verdict,suggested_severity,reason)
    VALUES ('${randomUUID()}','${tenantId}','${resolutionId}','${findingId}',
      'CONFIRMED','HIGH','unverified token');
  `);

  return { sessionId, runId, decisionId, findingId, conflictId };
}

/**
 * 清理本次测试创建的业务数据。
 *
 * 先删会话（级联清掉 Run/Decision/Evidence/Conflict/HumanReview），再尝试删租户。
 * 租户行可能被身份/审计等既有外键阻止删除——此时保留空租户，不强行删表，
 * 已创建的审查数据一定被清掉。
 */
export function cleanupTenant(tenantId: string): void {
  try {
    psql(`DELETE FROM change_review_sessions WHERE tenant_id='${tenantId}';`);
  } catch (error) {
    console.warn(`[e2e] session cleanup failed for ${tenantId}: ${String(error).slice(0, 160)}`);
  }
  try {
    psql(`DELETE FROM tenants WHERE id='${tenantId}';`);
  } catch {
    // 外键阻止时保留空租户；业务数据已在上面删除。
  }
}
