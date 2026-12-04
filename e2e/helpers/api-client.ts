/** 真实 HTTP 客户端：E2E 的租户与数据准备不使用 mock。 */
const API_ORIGIN = process.env.IPX_E2E_API_ORIGIN ?? "http://127.0.0.1:18000";

export interface Account {
  tenantId: string;
  userId: string;
  tenantSlug: string;
  email: string;
  password: string;
  token: string;
}

function unique(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

async function request<T>(
  path: string,
  init: { method?: string; body?: unknown; token?: string; headers?: Record<string, string> } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(init.headers ?? {}),
  };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.token) headers.Authorization = `Bearer ${init.token}`;
  const response = await fetch(`${API_ORIGIN}${path}`, {
    method: init.method ?? "GET",
    headers,
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`${init.method ?? "GET"} ${path} -> ${response.status}: ${text.slice(0, 400)}`);
  }
  return (text ? JSON.parse(text) : null) as T;
}

export async function registerTenant(label: string): Promise<Account> {
  const email = `${unique("e2e")}@example.test`;
  const password = "e2e-password-123";
  const body = await request<{
    access_token: string;
    tenant_slug: string;
    user: { id: string; tenant_id: string };
  }>("/api/auth/register", {
    method: "POST",
    body: { tenant_name: `${label} ${unique("t")}`, name: "E2E User", email, password },
  });
  return {
    tenantId: body.user.tenant_id,
    userId: body.user.id,
    tenantSlug: body.tenant_slug,
    email,
    password,
    token: body.access_token,
  };
}

export function apiGet<T>(account: Account, path: string): Promise<T> {
  return request<T>(path, { token: account.token });
}

export function apiPost<T>(
  account: Account,
  path: string,
  body: unknown,
  headers: Record<string, string> = {},
): Promise<T> {
  return request<T>(path, { method: "POST", body, token: account.token, headers });
}
