/**
 * 后端 OpenAPI 契约生成的类型入口。
 *
 * 生成链路（不要手改生成文件）：
 *
 *     python3 scripts/export_openapi.py          # FastAPI → contracts/openapi/ipx-api-v1.json
 *     npm run api:types                          # JSON → contracts/openapi/ipx-api.d.ts
 *
 * CI 用 `npm run api:types:check` 重新生成并 diff，生成文件过期即失败。
 *
 * 用法：只引用 `components["schemas"]` 里的响应模型，请求体与路径类型同理可从
 * `paths` 取。前端不再为后端已有的响应另写一份 interface——后端改字段时，
 * 这里的类型会跟着变，`tsc --noEmit` 就能发现不兼容。
 */
import type { components, paths } from "../../../contracts/openapi/ipx-api";

/** 后端响应模型（`components.schemas`）。 */
export type Schemas = components["schemas"];

/** 某条路径的请求/响应类型，例如 `Paths["/api/change-reviews/sessions"]["get"]`。 */
export type Paths = paths;

export type { components, paths };
