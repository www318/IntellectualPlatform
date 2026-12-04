//! BW-06-03：任务计划校验器（桌面侧 Planner）。
//!
//! 分工说明：多步任务的 LLM 规划发生在网关侧（Agent 本身就是 Planner），
//! 桌面端不内嵌模型推理。本模块负责的是任务书要求的另一半：
//! Goal/Plan 校验、步骤依赖检查、期望结果规范化、风险估算与预算估算。
//! Planner 不接触 WebView，全部逻辑可单测。

use serde::Serialize;
use serde_json::{json, Value};

use super::risk::{estimate_step_risk, RiskLevel};
use super::task_policy::{check_planned_steps, BudgetCheck, TaskBudget};
use super::task_step::{BrowserTaskStep, STEP_ACTIONS};

/// 每个导航/读取步骤的保守运行时间估算（秒）。
const PER_STEP_SECONDS: u64 = 15;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanValidation {
    pub steps: Vec<BrowserTaskStep>,
    /// 计划中最高估算风险，用于向用户预告哪些步骤可能需要审批。
    pub estimated_risk: RiskLevel,
    pub needs_approval: bool,
    pub estimated_runtime_seconds: u64,
}

fn input_object(step: &Value) -> Result<Value, String> {
    match step.get("input") {
        None | Some(Value::Null) => Ok(json!({})),
        Some(value @ Value::Object(_)) => Ok(value.clone()),
        _ => Err("步骤 input 必须是对象".to_string()),
    }
}

fn require_text<'a>(
    input: &'a Value,
    key: &str,
    max: usize,
    where_: &str,
) -> Result<&'a str, String> {
    let value = input
        .get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .ok_or_else(|| format!("{where_} 缺少 {key}"))?;
    if value.len() > max {
        return Err(format!("{where_} 的 {key} 超过 {max} 字节"));
    }
    Ok(value)
}

/// 校验并规范化计划步骤列表。任何一步不合法都整体拒绝，
/// 避免执行到一半才发现计划残缺。
pub fn validate_plan(
    task_id: &str,
    steps: &Value,
    budget: &TaskBudget,
) -> Result<PlanValidation, String> {
    let items = steps
        .as_array()
        .ok_or_else(|| "steps 必须是数组".to_string())?;
    if let BudgetCheck::Exceeded(message) = check_planned_steps(budget, items.len()) {
        return Err(message);
    }

    let mut normalized = Vec::with_capacity(items.len());
    let mut worst = RiskLevel::Medium;
    let mut estimated_runtime = 0u64;
    // 依赖跟踪：click/fill/verify 需要之前有步骤产生过快照。
    let mut has_snapshot = false;

    for (index, step) in items.iter().enumerate() {
        let sequence = (index + 1) as u32;
        let where_ = format!("第 {sequence} 步");
        let action = step
            .get("action")
            .and_then(Value::as_str)
            .map(str::trim)
            .ok_or_else(|| format!("{where_} 缺少 action"))?;
        if !STEP_ACTIONS.contains(&action) {
            return Err(format!("{where_} 不支持动作 {action}"));
        }
        let mut input = input_object(step)?;
        match action {
            "navigate" => {
                let url = require_text(&input, "url", 2048, &where_)?.to_string();
                if url.len() < 8 {
                    return Err(format!("{where_} 的 url 过短"));
                }
                input["url"] = json!(url);
            }
            "click" => {
                if !has_snapshot {
                    return Err(format!("{where_} click 之前必须先 read_page 获取元素引用"));
                }
                let reference = require_text(&input, "ref", 64, &where_)?.to_string();
                input["ref"] = json!(reference);
            }
            "fill" => {
                if !has_snapshot {
                    return Err(format!("{where_} fill 之前必须先 read_page 获取元素引用"));
                }
                let reference = require_text(&input, "ref", 64, &where_)?.to_string();
                let text = require_text(&input, "text", 4_000, &where_)?.to_string();
                input["ref"] = json!(reference);
                input["text"] = json!(text);
            }
            "wait" => {
                let ms = input
                    .get("ms")
                    .and_then(Value::as_u64)
                    .ok_or_else(|| format!("{where_} wait 缺少 ms"))?;
                if ms == 0 || ms > 30_000 {
                    return Err(format!("{where_} 的等待时长必须在 1..=30000 毫秒"));
                }
                estimated_runtime += ms.div_ceil(1_000);
            }
            "verify" => {
                if !has_snapshot {
                    return Err(format!("{where_} verify 之前必须先读取页面"));
                }
                let contains = require_text(&input, "contains", 512, &where_)?.to_string();
                input["contains"] = json!(contains);
            }
            "read_page" => {}
            _ => unreachable!("action 已在上方校验"),
        }
        // 期望结果规范化：可选 expect.contains。
        if let Some(expect) = input.get("expect") {
            if !expect.is_object() {
                return Err(format!("{where_} 的 expect 必须是对象"));
            }
        }
        let assessment = estimate_step_risk(action, &input);
        if assessment.level > worst {
            worst = assessment.level;
        }
        estimated_runtime += PER_STEP_SECONDS;
        if matches!(action, "read_page" | "click" | "fill") {
            has_snapshot = true;
        }
        normalized.push(BrowserTaskStep::new(task_id, sequence, action, input));
    }

    if worst == RiskLevel::Critical {
        return Err("计划包含支付、删除等不可逆操作，任务被拒绝；请改为人工执行".to_string());
    }

    Ok(PlanValidation {
        steps: normalized,
        estimated_risk: worst,
        needs_approval: worst == RiskLevel::High,
        estimated_runtime_seconds: estimated_runtime.min(budget.max_runtime_seconds),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn budget() -> TaskBudget {
        TaskBudget::default()
    }

    #[test]
    fn valid_login_plan_is_normalized() {
        let steps = json!([
            {"action": "navigate", "input": {"url": "https://example.com/login"}},
            {"action": "read_page"},
            {"action": "fill", "input": {"ref": "e1", "text": "hello"}},
            {"action": "click", "input": {"ref": "e2"}},
            {"action": "verify", "input": {"contains": "Welcome"}}
        ]);
        let plan = validate_plan("bt1", &steps, &budget()).unwrap();
        assert_eq!(plan.steps.len(), 5);
        assert!(plan.steps[0].side_effect);
        assert!(!plan.steps[1].side_effect);
        assert!(plan.estimated_runtime_seconds > 0);
    }

    #[test]
    fn click_without_preceding_read_page_is_rejected() {
        let steps = json!([
            {"action": "navigate", "input": {"url": "https://example.com"}},
            {"action": "click", "input": {"ref": "e1"}}
        ]);
        let error = validate_plan("bt1", &steps, &budget()).unwrap_err();
        assert!(error.contains("read_page"));
    }

    #[test]
    fn critical_keywords_reject_the_whole_plan() {
        let steps = json!([
            {"action": "read_page"},
            {"action": "click", "input": {"ref": "删除账户"}}
        ]);
        let error = validate_plan("bt1", &steps, &budget()).unwrap_err();
        assert!(error.contains("不可逆"));
    }

    #[test]
    fn high_risk_plan_flags_approval_need() {
        let steps = json!([
            {"action": "read_page"},
            {"action": "click", "input": {"ref": "提交订单"}}
        ]);
        let plan = validate_plan("bt1", &steps, &budget()).unwrap();
        assert!(plan.needs_approval);
    }

    #[test]
    fn oversized_plan_exceeds_step_budget() {
        let mut steps = Vec::new();
        for _ in 0..25 {
            steps.push(json!({"action": "read_page"}));
        }
        let error = validate_plan("bt1", &Value::Array(steps), &budget()).unwrap_err();
        assert!(error.contains("超过预算"));
    }

    #[test]
    fn malformed_steps_are_rejected() {
        assert!(validate_plan("bt1", &json!("nope"), &budget()).is_err());
        assert!(validate_plan("bt1", &json!([]), &budget()).is_err());
        assert!(validate_plan("bt1", &json!([{"action": "teleport"}]), &budget()).is_err());
        assert!(validate_plan(
            "bt1",
            &json!([{"action": "wait", "input": {"ms": 999999}}]),
            &budget()
        )
        .is_err());
    }
}
