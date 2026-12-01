-- V054：Plugin L1 声明式运行时字段。
--
-- plugins 表（V052）只登记「扩展 IPX 产品能力的插件」，不承载运行时治理。
-- 这里补上两份声明式契约，交给 packages/plugin_runtime 求值：
--
-- * permissions_json：插件运行所需的 <resource>:<action> 权限集合；
-- * hooks_json：声明式 hook 规则（event + 匹配条件 + 动作）。
--
-- 两者都是 JSON，落库前由 manifest 校验层把关（格式、semver、tool 域权限
-- 绑定、post_invoke 只允许 observe）。凭证一律不得放进这里，沿用
-- 「环境变量名引用」约定。

ALTER TABLE plugins
    ADD COLUMN IF NOT EXISTS permissions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS hooks_json JSONB NOT NULL DEFAULT '[]'::jsonb;
