//! Agent 动作风险分级。
//!
//! 风险不能只看动作类型：支付、删除等不可逆操作无论是否审批都不允许 Agent
//! 自主执行；提交订单、填写个人信息属于高风险，必须携带一次性审批令牌。
//! 分级只做保守的语义匹配，宁可多要求一次审批，也不放宽不可逆操作。

use serde::Serialize;

use super::snapshot::BrowserElement;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum RiskLevel {
    Medium,
    High,
    Critical,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RiskAssessment {
    pub level: RiskLevel,
    pub reason: &'static str,
}

fn normalize(value: &str) -> String {
    value.to_lowercase()
}

fn matches_any(haystack: &str, patterns: &[&str]) -> bool {
    patterns.iter().any(|pattern| haystack.contains(pattern))
}

const CRITICAL_PATTERNS: [&str; 14] = [
    "pay",
    "payment",
    "checkout",
    "purchase",
    "transfer",
    "withdraw",
    "delete",
    "remove account",
    "支付",
    "付款",
    "转账",
    "提现",
    "删除",
    "注销",
];

const HIGH_CLICK_PATTERNS: [&str; 12] = [
    "submit",
    "place order",
    "confirm",
    "subscribe",
    "upload",
    "提交",
    "下单",
    "确认",
    "订阅",
    "上传",
    "购买",
    "授权",
];

const PERSONAL_DATA_PATTERNS: [&str; 24] = [
    "full name",
    "first name",
    "last name",
    "e-mail",
    "email",
    "phone",
    "mobile",
    "address",
    "zip",
    "postal",
    "birth",
    "passport",
    "id number",
    "social security",
    "姓名",
    "名字",
    "邮箱",
    "电话",
    "手机",
    "地址",
    "邮编",
    "生日",
    "身份证",
    "护照",
];

/// 对一次点击/填写做风险分级。只读动作不经过这里。
pub fn classify(kind: &str, element: &BrowserElement) -> RiskAssessment {
    let label = normalize(&format!(
        "{} {} {}",
        element.name, element.placeholder, element.role
    ));

    if kind == "click" && matches_any(&label, &CRITICAL_PATTERNS) {
        return RiskAssessment {
            level: RiskLevel::Critical,
            reason: "支付、转账或删除类不可逆操作不允许 Agent 自动执行",
        };
    }
    if kind == "click" && matches_any(&label, &HIGH_CLICK_PATTERNS) {
        return RiskAssessment {
            level: RiskLevel::High,
            reason: "提交订单或触发业务变更需要人工审批",
        };
    }
    if kind == "fill" && matches_any(&label, &PERSONAL_DATA_PATTERNS) {
        return RiskAssessment {
            level: RiskLevel::High,
            reason: "填写个人信息需要人工审批",
        };
    }
    RiskAssessment {
        level: RiskLevel::Medium,
        reason: "受控执行，执行前已完成可执行性校验",
    }
}

/// 计划期风险估算（BW-06-03）。
///
/// Planner 阶段拿不到 DOM 元素，只能对步骤输入做保守的关键词匹配；
/// 执行期仍以 `classify` 的真实元素分级为准，这里只用于预算与审批预告。
pub fn estimate_step_risk(action: &str, input: &serde_json::Value) -> RiskAssessment {
    if !matches!(action, "click" | "fill") {
        return RiskAssessment {
            level: RiskLevel::Medium,
            reason: "只读或导航类步骤，执行期再做 URL / 可执行性校验",
        };
    }
    let haystack = normalize(&format!(
        "{} {}",
        input.get("ref").and_then(|v| v.as_str()).unwrap_or(""),
        input.get("text").and_then(|v| v.as_str()).unwrap_or("")
    ));
    if matches_any(&haystack, &CRITICAL_PATTERNS) {
        return RiskAssessment {
            level: RiskLevel::Critical,
            reason: "计划文本包含支付、转账或删除类关键词",
        };
    }
    if matches_any(&haystack, &HIGH_CLICK_PATTERNS)
        || matches_any(&haystack, &PERSONAL_DATA_PATTERNS)
    {
        return RiskAssessment {
            level: RiskLevel::High,
            reason: "计划文本提示该步骤可能需要人工审批",
        };
    }
    RiskAssessment {
        level: RiskLevel::Medium,
        reason: "普通交互步骤",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser::snapshot::BrowserElement;

    fn element(name: &str, placeholder: &str) -> BrowserElement {
        BrowserElement {
            ref_id: "e1".into(),
            role: "button".into(),
            name: name.into(),
            tag_name: "button".into(),
            input_type: String::new(),
            placeholder: placeholder.into(),
            visible: true,
            enabled: true,
            editable: false,
            dom_path: "body > button".into(),
        }
    }

    #[test]
    fn payment_and_delete_are_never_auto_executed() {
        assert_eq!(
            classify("click", &element("Pay now", "")).level,
            RiskLevel::Critical
        );
        assert_eq!(
            classify("click", &element("删除账户", "")).level,
            RiskLevel::Critical
        );
    }

    #[test]
    fn order_submission_requires_approval() {
        assert_eq!(
            classify("click", &element("提交订单", "")).level,
            RiskLevel::High
        );
        assert_eq!(
            classify("click", &element("Subscribe", "")).level,
            RiskLevel::High
        );
    }

    #[test]
    fn personal_data_fields_require_approval() {
        assert_eq!(
            classify("fill", &element("", "邮箱")).level,
            RiskLevel::High
        );
        assert_eq!(
            classify("fill", &element("Search", "")).level,
            RiskLevel::Medium
        );
    }

    #[test]
    fn ordinary_click_is_medium() {
        assert_eq!(
            classify("click", &element("Sign in", "")).level,
            RiskLevel::Medium
        );
    }

    #[test]
    fn plan_estimation_flags_keywords_conservatively() {
        use serde_json::json;
        assert_eq!(
            estimate_step_risk("click", &json!({"ref": "提交订单按钮"})).level,
            RiskLevel::High
        );
        assert_eq!(
            estimate_step_risk("click", &json!({"ref": "pay now"})).level,
            RiskLevel::Critical
        );
        assert_eq!(
            estimate_step_risk("read_page", &json!({})).level,
            RiskLevel::Medium
        );
        assert_eq!(
            estimate_step_risk("click", &json!({"ref": "next"})).level,
            RiskLevel::Medium
        );
    }
}
