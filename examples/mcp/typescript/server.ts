/**
 * IPX MCP reference server — TypeScript (Node.js built-ins only).
 *
 * Implements the IPX MCP Tool Protocol v1:
 *   - JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
 *   - HMAC identity context `ipx-mcp-context-v1`
 *   - the shared `crm_customer_lookup` tool
 *
 * Run:
 *   IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8202 node server.ts
 *
 * Node 22.6+ strips the type annotations natively, so no build step and no
 * third-party dependency is required.
 */
import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";

const SIGNATURE_VERSION = "ipx-mcp-context-v1";
const PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26"];
const MAX_BODY_BYTES = 2 * 1024 * 1024;
const CLOCK_SKEW_SECONDS = 300;
const AUTH_MODES = ["hmac", "bearer"];

const ERR_PARSE = -32700;
const ERR_INVALID_REQUEST = -32600;
const ERR_METHOD_NOT_FOUND = -32601;
const ERR_INVALID_PARAMS = -32602;
const ERR_INTERNAL = -32603;
const ERR_UNAUTHORIZED = -32001;
const ERR_TOOL_NOT_FOUND = -32002;

const TOOL_NAME = "crm_customer_lookup";
const TOOL_SCHEMA = {
  type: "object",
  properties: { customer_id: { type: "string" } },
  required: ["customer_id"],
  additionalProperties: false,
};

// The second tool of the reference chain: it consumes the output of the first
// one, which is what the orchestrator dependency handling is verified against.
const REPORT_TOOL_NAME = "crm_customer_report";
const REPORT_TOOL_SCHEMA = {
  type: "object",
  properties: { customer_id: { type: "string" }, level: { type: "string" } },
  required: ["customer_id", "level"],
  additionalProperties: false,
};

const CUSTOMERS: Record<string, { customer_id: string; name: string; level: string }> = {
  "C-10086": { customer_id: "C-10086", name: "张三", level: "VIP" },
  "C-10087": { customer_id: "C-10087", name: "李四", level: "NORMAL" },
};

class JsonRpcError extends Error {
  code: number;
  httpStatus: number;
  constructor(code: number, message: string, httpStatus = 200) {
    super(message);
    this.code = code;
    this.httpStatus = httpStatus;
  }
}

/** The authentication mode of this server. */
function authMode(): string {
  return (process.env.IPX_MCP_AUTH_MODE ?? "hmac").trim().toLowerCase();
}

function canonicalContext(
  tenantId: string,
  userId: string,
  agentId: string,
  approvalId: string,
  timestamp: string,
  nonce: string,
  method: string,
  path: string,
  body: Buffer,
): string {
  const bodyHash = createHash("sha256").update(body).digest("hex");
  return [
    SIGNATURE_VERSION,
    tenantId,
    userId,
    agentId,
    approvalId,
    timestamp,
    nonce,
    method.toUpperCase(),
    path,
    bodyHash,
  ].join("\n");
}

function sign(
  secret: string,
  tenantId: string,
  userId: string,
  agentId: string,
  approvalId: string,
  timestamp: string,
  nonce: string,
  method: string,
  path: string,
  body: Buffer,
): string {
  const canonical = canonicalContext(
    tenantId, userId, agentId, approvalId, timestamp, nonce, method, path, body,
  );
  return createHmac("sha256", secret).update(canonical, "utf8").digest("hex");
}

function verify(secret: string, headers: Record<string, string | string[] | undefined>, method: string, path: string, body: Buffer): void {
  const read = (name: string): string => {
    const value = headers[name];
    return Array.isArray(value) ? (value[0] ?? "") : (value ?? "");
  };
  if (read("x-ipx-signature-version") !== SIGNATURE_VERSION) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, `unsupported signature version, expected ${SIGNATURE_VERSION}`);
  }
  const tenantId = read("x-ipx-tenant-id");
  const userId = read("x-ipx-user-id");
  const agentId = read("x-ipx-agent-id");
  const approvalId = read("x-ipx-approval-id");
  const timestamp = read("x-ipx-timestamp");
  const nonce = read("x-ipx-nonce");
  const signature = read("x-ipx-signature");
  if (![tenantId, userId, agentId, timestamp, nonce].every((value) => value.trim().length > 0)) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "missing identity context");
  }
  const skew = Math.abs(Math.floor(Date.now() / 1000) - Number.parseInt(timestamp, 10));
  if (!Number.isFinite(skew) || skew > CLOCK_SKEW_SECONDS) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "request timestamp outside the allowed window");
  }
  const expected = sign(secret, tenantId, userId, agentId, approvalId, timestamp, nonce, method, path, body);
  const provided = Buffer.from(signature.trim().toLowerCase(), "utf8");
  const computed = Buffer.from(expected, "utf8");
  if (provided.length !== computed.length || !timingSafeEqual(provided, computed)) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "invalid internal signature");
  }
}

/** Validate a plain bearer token, used by enterprise facing tool servers. */
function verifyBearer(headers: Record<string, string | string[] | undefined>): void {
  const expected = process.env.IPX_MCP_EXAMPLE_TOKEN ?? "";
  if (!expected) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "IPX_MCP_EXAMPLE_TOKEN is not configured");
  }
  const raw = headers["authorization"];
  const header = Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "");
  const prefix = "bearer ";
  if (!header.toLowerCase().startsWith(prefix)) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "missing bearer token");
  }
  const supplied = header.slice(prefix.length).trim();
  const a = Buffer.from(expected, "utf8");
  const b = Buffer.from(supplied, "utf8");
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    throw new JsonRpcError(ERR_UNAUTHORIZED, "invalid bearer token");
  }
}

/** Authenticate a request according to the configured mode. */
function authenticate(secret: string, headers: Record<string, string | string[] | undefined>, method: string, path: string, body: Buffer): void {
  const mode = authMode();
  if (mode === "bearer") {
    verifyBearer(headers);
    return;
  }
  if (mode !== "hmac") {
    throw new JsonRpcError(ERR_UNAUTHORIZED, `unsupported auth mode: ${mode}`);
  }
  verify(secret, headers, method, path, body);
}

/** The MCP transport requires the client to accept both content types. */
function checkAccept(headers: Record<string, string | string[] | undefined>): void {
  const raw = headers["accept"];
  const accept = (Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "")).toLowerCase();
  if (!accept.includes("application/json") || !accept.includes("text/event-stream")) {
    throw new JsonRpcError(ERR_INVALID_REQUEST, "Accept must include application/json and text/event-stream", 406);
  }
}

/** A protocol version the server does not implement must be refused. */
function checkProtocolVersion(headers: Record<string, string | string[] | undefined>): void {
  const raw = headers["mcp-protocol-version"];
  const version = (Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "")).trim();
  if (version && !PROTOCOL_VERSIONS.includes(version)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, `unsupported MCP protocol version: ${version}`);
  }
}

function validateArguments(args: unknown): Record<string, string> {
  if (typeof args !== "object" || args === null || Array.isArray(args)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "arguments must be an object");
  }
  const record = args as Record<string, unknown>;
  if (!("customer_id" in record)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "missing required argument: customer_id");
  }
  for (const key of Object.keys(record)) {
    if (key !== "customer_id") {
      throw new JsonRpcError(ERR_INVALID_PARAMS, `unexpected argument: ${key}`);
    }
  }
  if (typeof record.customer_id !== "string") {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "argument customer_id must be a string");
  }
  if (record.customer_id.trim().length === 0) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "customer_id must not be blank");
  }
  return { customer_id: record.customer_id };
}

function buildReport(args: unknown) {
  if (typeof args !== "object" || args === null || Array.isArray(args)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "arguments must be an object");
  }
  const record = args as Record<string, unknown>;
  for (const key of REPORT_TOOL_SCHEMA.required) {
    if (!(key in record)) {
      throw new JsonRpcError(ERR_INVALID_PARAMS, `missing required argument: ${key}`);
    }
  }
  for (const key of Object.keys(record)) {
    if (!REPORT_TOOL_SCHEMA.properties[key as keyof typeof REPORT_TOOL_SCHEMA.properties]) {
      throw new JsonRpcError(ERR_INVALID_PARAMS, `unexpected argument: ${key}`);
    }
  }
  if (typeof record.level !== "string") {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "argument level must be a string");
  }
  const level = record.level.trim();
  if (!["VIP", "NORMAL", "UNKNOWN"].includes(level)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "level must be VIP, NORMAL or UNKNOWN");
  }
  const customerId = String(record.customer_id).trim();
  return {
    customer_id: customerId,
    level,
    report: `客户 ${customerId} 等级 ${level}，经营分析报告已生成`,
  };
}

function lookupCustomer(args: unknown) {
  const { customer_id } = validateArguments(args);
  const key = customer_id.trim();
  return CUSTOMERS[key] ?? { customer_id: key, name: "未知客户", level: "UNKNOWN" };
}

function handleRpc(message: unknown): unknown {
  if (typeof message !== "object" || message === null || Array.isArray(message)) {
    throw new JsonRpcError(ERR_INVALID_REQUEST, "request must be a JSON-RPC object");
  }
  const envelope = message as Record<string, unknown>;
  if (envelope.jsonrpc !== "2.0" || typeof envelope.method !== "string") {
    throw new JsonRpcError(ERR_INVALID_REQUEST, "invalid JSON-RPC envelope");
  }
  const method = envelope.method;
  const params = (envelope.params ?? {}) as Record<string, unknown>;
  if (typeof params !== "object" || params === null || Array.isArray(params)) {
    throw new JsonRpcError(ERR_INVALID_PARAMS, "params must be an object");
  }
  if (method === "initialize") {
    const requested = (params.protocolVersion as string) ?? PROTOCOL_VERSIONS[0];
    if (!PROTOCOL_VERSIONS.includes(requested)) {
      throw new JsonRpcError(ERR_INVALID_PARAMS, "unsupported MCP protocol version");
    }
    return {
      protocolVersion: requested,
      capabilities: { tools: { listChanged: false } },
      serverInfo: { name: "ipx-mcp-reference-typescript", version: "1.0.0" },
    };
  }
  if (method === "ping") {
    return {};
  }
  if (method === "tools/list") {
    return {
      tools: [
        { name: TOOL_NAME, description: "查询企业 CRM 客户信息", inputSchema: TOOL_SCHEMA },
        { name: REPORT_TOOL_NAME, description: "根据客户等级生成经营分析报告", inputSchema: REPORT_TOOL_SCHEMA },
      ],
    };
  }
  if (method === "tools/call") {
    if (params.name !== TOOL_NAME && params.name !== REPORT_TOOL_NAME) {
      throw new JsonRpcError(ERR_TOOL_NOT_FOUND, `unknown tool: ${String(params.name)}`);
    }
    if (params.name === REPORT_TOOL_NAME) {
      const report = buildReport(params.arguments ?? {});
      return {
        content: [{ type: "text", text: report.report }],
        structuredContent: report,
        isError: false,
      };
    }
    const record = lookupCustomer(params.arguments ?? {});
    const summary = `客户 ${record.customer_id} 姓名 ${record.name} 等级 ${record.level}`;
    return {
      content: [{ type: "text", text: summary }],
      structuredContent: record,
      isError: false,
    };
  }
  throw new JsonRpcError(ERR_METHOD_NOT_FOUND, `unknown method: ${method}`);
}

function sendJson(res: import("node:http").ServerResponse, status: number, payload: unknown): void {
  const body = Buffer.from(JSON.stringify(payload), "utf8");
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Content-Length": body.length });
  res.end(body);
}

const server = createServer((req, res) => {
  const path = (req.url ?? "/").split("?")[0];
  if (req.method === "GET" && path === "/health") {
    sendJson(res, 200, {
      status: "ok",
      service: "ipx-mcp-reference-typescript",
      protocol: SIGNATURE_VERSION,
      auth_mode: authMode(),
      timestamp: Math.floor(Date.now() / 1000),
    });
    return;
  }
  if (req.method !== "POST" || path !== "/mcp") {
    sendJson(res, 404, { error: "not found" });
    return;
  }
  const chunks: Buffer[] = [];
  let size = 0;
  req.on("data", (chunk: Buffer) => {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      sendJson(res, 413, { error: "request too large" });
      req.destroy();
      return;
    }
    chunks.push(chunk);
  });
  req.on("end", () => {
    const body = Buffer.concat(chunks);
    const secret = process.env.IPX_INTERNAL_HMAC_SECRET ?? "";
    if (authMode() === "hmac" && !secret) {
      sendJson(res, 200, { jsonrpc: "2.0", error: { code: ERR_INTERNAL, message: "IPX_INTERNAL_HMAC_SECRET is not configured" } });
      return;
    }
    try {
      checkAccept(req.headers);
      checkProtocolVersion(req.headers);
      authenticate(secret, req.headers, "POST", path, body);
    } catch (error) {
      const code = error instanceof JsonRpcError ? error.code : ERR_UNAUTHORIZED;
      const message = error instanceof Error ? error.message : "unauthorized";
      const status = error instanceof JsonRpcError ? error.httpStatus : 200;
      sendJson(res, status, { jsonrpc: "2.0", error: { code, message } });
      return;
    }
    let message: unknown;
    try {
      message = JSON.parse(body.toString("utf8"));
    } catch {
      sendJson(res, 200, { jsonrpc: "2.0", error: { code: ERR_PARSE, message: "request body is not valid JSON" } });
      return;
    }
    const envelope = message as Record<string, unknown>;
    if (typeof envelope?.method === "string" && envelope.method.startsWith("notifications/")) {
      res.writeHead(202, { "Content-Length": 0 });
      res.end();
      return;
    }
    const requestId = envelope?.id ?? null;
    try {
      const result = handleRpc(message);
      sendJson(res, 200, { jsonrpc: "2.0", id: requestId, result });
    } catch (error) {
      const code = error instanceof JsonRpcError ? error.code : ERR_INTERNAL;
      const message = error instanceof Error ? error.message : String(error);
      const status = error instanceof JsonRpcError ? error.httpStatus : 200;
      sendJson(res, status, { jsonrpc: "2.0", id: requestId, error: { code, message } });
    }
  });
});

const port = Number.parseInt(process.env.IPX_MCP_PORT ?? "8202", 10);
server.listen(port, "127.0.0.1");
