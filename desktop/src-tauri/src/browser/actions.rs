//! Agent 页面动作执行器。
//!
//! 执行前依次校验：快照存在 → 标签一致 → 页面未导航 → 元素引用属于该快照 →
//! 引用未过期 → 元素仍存在且语义未变化 → 可见 / 可用 / 未被遮挡。任一条件
//! 不满足都拒绝执行，而不是把 DOM 的 `.click()` 结果当成成功。
//!
//! 审批由上游设备工具审批链路完成；这里额外生成一次性审批令牌，把「批准的
//! 动作」与「真正执行的动作」用动作哈希绑定，防止批准后被替换目标。

use std::collections::HashMap;

use serde::Serialize;

use super::snapshot::{BrowserElement, ELEMENT_TTL_MS};
use super::store::{new_id, now_ms};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ApprovalToken {
    pub approval_id: String,
    pub action_hash: String,
    pub tab_id: String,
    pub snapshot_id: String,
    pub expires_at: i64,
    pub used: bool,
}

#[derive(Debug, Default)]
pub struct ApprovalStore {
    tokens: HashMap<String, ApprovalToken>,
}

impl ApprovalStore {
    pub fn grant(
        &mut self,
        action_hash: &str,
        tab_id: &str,
        snapshot_id: &str,
        ttl_ms: i64,
    ) -> ApprovalToken {
        let token = ApprovalToken {
            approval_id: new_id("a"),
            action_hash: action_hash.to_string(),
            tab_id: tab_id.to_string(),
            snapshot_id: snapshot_id.to_string(),
            expires_at: now_ms() + ttl_ms,
            used: false,
        };
        self.tokens.insert(token.approval_id.clone(), token.clone());
        token
    }

    pub fn consume(
        &mut self,
        approval_id: &str,
        action_hash: &str,
        tab_id: &str,
        snapshot_id: &str,
    ) -> Result<(), String> {
        let token = self
            .tokens
            .get_mut(approval_id)
            .ok_or_else(|| "审批令牌不存在或已失效".to_string())?;
        if token.used {
            return Err("该审批令牌已被使用".to_string());
        }
        if token.expires_at < now_ms() {
            return Err("审批令牌已过期".to_string());
        }
        if token.action_hash != action_hash
            || token.tab_id != tab_id
            || token.snapshot_id != snapshot_id
        {
            return Err("审批内容与实际操作不一致，已拒绝执行".to_string());
        }
        token.used = true;
        Ok(())
    }
}

#[derive(Debug, Clone)]
pub struct ResolvedAction {
    pub element: BrowserElement,
    pub snapshot_url: String,
    pub action_hash: String,
}

/// 只做只读校验，不接触页面；调用方在释放管理器锁之后再执行脚本。
#[allow(clippy::too_many_arguments)]
pub fn resolve(
    tab_id: &str,
    current_url: &str,
    current_generation: u64,
    current_navigation_id: &str,
    snapshot: &super::snapshot::BrowserSnapshot,
    ref_id: &str,
    kind: &str,
    value: &str,
) -> Result<ResolvedAction, String> {
    if snapshot.tab_id != tab_id {
        return Err("快照不属于当前标签页".to_string());
    }
    if snapshot.navigation_id != current_navigation_id {
        return Err("页面已导航，请重新读取页面".to_string());
    }
    if snapshot.generation != current_generation {
        return Err("页面已发生变化，请重新读取页面".to_string());
    }
    if now_ms() - snapshot.captured_at > ELEMENT_TTL_MS {
        return Err("元素引用已过期，请重新读取页面".to_string());
    }
    if !super::url_policy::same_document(&snapshot.url, current_url) {
        return Err("页面已导航，请重新读取页面".to_string());
    }
    let element = snapshot
        .element(ref_id)
        .cloned()
        .ok_or_else(|| "元素引用不存在，请重新读取页面".to_string())?;
    if !element.enabled {
        return Err("目标元素当前不可用".to_string());
    }
    if kind == "fill" && !element.editable {
        return Err("目标元素不可编辑".to_string());
    }
    let action_hash = hash_action(
        kind,
        tab_id,
        &snapshot.navigation_id,
        &snapshot.snapshot_id,
        ref_id,
        value,
    );
    Ok(ResolvedAction {
        element,
        snapshot_url: snapshot.url.clone(),
        action_hash,
    })
}

pub fn hash_action(
    kind: &str,
    tab_id: &str,
    navigation_id: &str,
    snapshot_id: &str,
    ref_id: &str,
    value: &str,
) -> String {
    // FNV-1a：只用于本地审批绑定与审计去重，不承担密码学用途。
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in format!("{kind}|{tab_id}|{navigation_id}|{snapshot_id}|{ref_id}|{value}").bytes() {
        hash ^= u64::from(byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{hash:016x}")
}

pub fn action_script(resolved: &ResolvedAction, kind: &str, value: &str) -> String {
    let spec = serde_json::json!({
        "action": kind,
        "value": value,
        "url": resolved.snapshot_url,
        "tag": resolved.element.tag_name,
        "role": resolved.element.role,
        "name": resolved.element.name,
        "domPath": resolved.element.dom_path,
    });
    format!(
        r#"(() => {{
  const spec = {spec};
  const norm = (value) => String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, 180).toLowerCase();
  const visible = (el) => {{
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 1 && rect.height > 1 && style.visibility !== 'hidden' && style.display !== 'none' && style.opacity !== '0';
  }};
  const nameOf = (el) => {{
    const labelled = el.getAttribute('aria-labelledby');
    if (labelled) {{
      const text = labelled.split(/\s+/).map((id) => document.getElementById(id)?.innerText || '').join(' ');
      if (text.trim()) return norm(text);
    }}
    const label = el.labels && el.labels[0] ? el.labels[0].innerText : '';
    return norm(el.getAttribute('aria-label') || label || el.getAttribute('placeholder') || el.getAttribute('title') || el.innerText || el.textContent || '');
  }};
  const current = () => location.href.split('#')[0];
  if (current() !== String(spec.url).split('#')[0]) return {{ error: '页面已导航，请重新读取页面' }};
  let el = null;
  try {{ el = document.querySelector(spec.domPath); }} catch (_) {{ el = null; }}
  if (!el && spec.tag) {{
    el = Array.from(document.querySelectorAll(spec.tag)).find((node) => !spec.name || nameOf(node) === norm(spec.name)) || null;
  }}
  if (!el) return {{ error: '目标元素已不存在，请重新读取页面' }};
  if (el.tagName.toLowerCase() !== spec.tag) return {{ error: '目标元素类型已变化，请重新读取页面' }};
  if (spec.name && nameOf(el) && nameOf(el) !== norm(spec.name)) return {{ error: '目标元素内容已变化，请重新读取页面' }};
  if (!visible(el)) return {{ error: '目标元素当前不可见' }};
  if (el.disabled || el.getAttribute('aria-disabled') === 'true') return {{ error: '目标元素当前不可用' }};
  el.scrollIntoView({{ block: 'center', inline: 'center' }});
  const rect = el.getBoundingClientRect();
  const x = Math.min(Math.max(rect.left + rect.width / 2, 0), Math.max(innerWidth - 1, 0));
  const y = Math.min(Math.max(rect.top + rect.height / 2, 0), Math.max(innerHeight - 1, 0));
  const top = document.elementFromPoint(x, y);
  if (top && top !== el && !el.contains(top) && !top.contains(el)) return {{ error: '目标元素被其他元素遮挡' }};
  if (spec.action === 'click') {{
    if (typeof el.focus === 'function') el.focus();
    el.click();
    return {{ status: 'clicked', name: nameOf(el), url: location.href }};
  }}
  if (spec.action === 'fill') {{
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el.isContentEditable)) return {{ error: '目标不是可填写的表单字段' }};
    if (el.readOnly) return {{ error: '目标当前只读' }};
    if (el.isContentEditable) {{
      el.textContent = spec.value;
    }} else {{
      const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')?.set;
      if (setter) setter.call(el, spec.value); else el.value = spec.value;
    }}
    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    return {{ status: 'filled', name: nameOf(el), url: location.href }};
  }}
  return {{ error: '不支持的操作' }};
}})()"#,
        spec = spec
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser::snapshot::BrowserSnapshot;

    fn snapshot() -> BrowserSnapshot {
        BrowserSnapshot {
            snapshot_id: "s1".into(),
            tab_id: "t1".into(),
            navigation_id: "nav1".into(),
            url: "https://example.com/login".into(),
            title: "Login".into(),
            captured_at: now_ms(),
            generation: 3,
            text: String::new(),
            elements: vec![BrowserElement {
                ref_id: "e1".into(),
                role: "button".into(),
                name: "Sign in".into(),
                tag_name: "button".into(),
                input_type: "".into(),
                placeholder: "".into(),
                visible: true,
                enabled: true,
                editable: false,
                dom_path: "body > button".into(),
            }],
            omitted: 0,
        }
    }

    #[test]
    fn stale_generation_is_rejected() {
        let error = resolve(
            "t1",
            "https://example.com/login",
            4,
            "nav1",
            &snapshot(),
            "e1",
            "click",
            "",
        )
        .unwrap_err();
        assert!(error.contains("重新读取"));
    }

    #[test]
    fn different_document_is_rejected() {
        let error = resolve(
            "t1",
            "https://example.com/other",
            3,
            "nav1",
            &snapshot(),
            "e1",
            "click",
            "",
        )
        .unwrap_err();
        assert!(error.contains("已导航"));
    }

    #[test]
    fn stale_navigation_is_rejected() {
        let error = resolve(
            "t1",
            "https://example.com/login",
            3,
            "nav2",
            &snapshot(),
            "e1",
            "click",
            "",
        )
        .unwrap_err();
        assert!(error.contains("已导航"));
    }

    #[test]
    fn resolved_action_has_stable_hash_binding() {
        let action = resolve(
            "t1",
            "https://example.com/login",
            3,
            "nav1",
            &snapshot(),
            "e1",
            "click",
            "",
        )
        .unwrap();
        let again = resolve(
            "t1",
            "https://example.com/login",
            3,
            "nav1",
            &snapshot(),
            "e1",
            "click",
            "",
        )
        .unwrap();
        assert_eq!(action.action_hash, again.action_hash);
        let other = resolve(
            "t1",
            "https://example.com/login",
            3,
            "nav1",
            &snapshot(),
            "e1",
            "click",
            "x",
        )
        .unwrap();
        assert_ne!(action.action_hash, other.action_hash);
    }

    #[test]
    fn approval_token_is_single_use_and_bound() {
        let mut store = ApprovalStore::default();
        let token = store.grant("hash", "t1", "s1", 60_000);
        assert!(store
            .consume(&token.approval_id, "hash", "t1", "s1")
            .is_ok());
        assert!(store
            .consume(&token.approval_id, "hash", "t1", "s1")
            .is_err());
        let other = store.grant("hash", "t1", "s1", 60_000);
        assert!(store
            .consume(&other.approval_id, "other", "t1", "s1")
            .is_err());
    }
}
