/**
 * 后端 OpenAPI 契约生成的类型入口（与 desktop/src/app/api-types.ts 同源）。
 *
 * 生成链路（不要手改生成文件）：
 *
 *     python3 scripts/export_openapi.py          # FastAPI → contracts/openapi/ipx-api-v1.json
 *     npm run api:types                          # JSON → contracts/openapi/ipx-api.d.ts
 *
 * CI 的 api-types job 用 `npm run api:types:check` 重新生成并 diff，生成文件过期
 * 即失败；随后对 web 跑 `npm run typecheck`。
 *
 * 用法：只引用 `components["schemas"]` 里的响应模型，请求体与路径类型同理可从
 * `paths` 取。现状：web 调用的后端操作没有一个声明了命名响应模型（2xx 的 schema
 * 全是空 `{}`，删除类接口是 204），所以 `api.ts` 目前没有可替换的域。等后端补上
 * `response_model` 后，这里就是唯一入口：不要再为后端已有的响应另写一份 interface。
 */
import type { components, paths } from "../../contracts/openapi/ipx-api";

/** 后端响应模型（`components.schemas`）。 */
export type Schemas = components["schemas"];

/** 某条路径的请求/响应类型，例如 `Paths["/api/auth/me"]["get"]`。 */
export type Paths = paths;

export type { components, paths };
