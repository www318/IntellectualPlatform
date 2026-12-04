//! Agent 页面快照。
//!
//! 快照只包含可序列化的语义信息（角色、可访问名称、可编辑性、结构化路径），
//! 不保存页面元素对象，也不依赖 CSS 选择器作为唯一定位依据。每次读取都会
//! 生成新的 `snapshot_id`，旧的元素引用在页面导航或 DOM 明显变化后失效。

use std::collections::{HashMap, VecDeque};

use serde::{Deserialize, Serialize};

use super::store::{new_id, now_ms};

const MAX_SNAPSHOTS_PER_TAB: usize = 20;
const SNAPSHOT_TTL_MS: i64 = 10 * 60 * 1000;
/// 元素引用有效期更短：动作必须紧跟在读取之后。
pub const ELEMENT_TTL_MS: i64 = 2 * 60 * 1000;

const SNAPSHOT_SCRIPT: &str = r#"(() => {
  const norm = (value) => String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, 180);
  const visible = (el) => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 1 && rect.height > 1 && style.visibility !== 'hidden' && style.display !== 'none' && style.opacity !== '0';
  };
  const domPath = (el) => {
    const parts = [];
    let node = el;
    let depth = 0;
    while (node && node.nodeType === 1 && depth < 8) {
      const tag = node.tagName.toLowerCase();
      let index = 1;
      let sibling = node;
      while ((sibling = sibling.previousElementSibling)) {
        if (sibling.tagName === node.tagName) index += 1;
      }
      parts.unshift(index > 1 ? `${tag}:nth-of-type(${index})` : tag);
      node = node.parentElement;
      depth += 1;
    }
    return parts.join(' > ');
  };
  const roleOf = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit.toLowerCase();
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'input') {
      if (type === 'checkbox' || type === 'radio') return type;
      if (type === 'submit' || type === 'button' || type === 'reset') return 'button';
      if (type === 'search') return 'searchbox';
      return 'textbox';
    }
    if (el.isContentEditable) return 'textbox';
    return tag;
  };
  const nameOf = (el) => {
    const labelled = el.getAttribute('aria-labelledby');
    if (labelled) {
      const text = labelled.split(/\s+/).map((id) => document.getElementById(id)?.innerText || '').join(' ');
      if (text.trim()) return norm(text);
    }
    const label = el.labels && el.labels[0] ? el.labels[0].innerText : '';
    return norm(el.getAttribute('aria-label') || label || el.getAttribute('placeholder') || el.getAttribute('title') || el.innerText || el.textContent || '');
  };
  const sensitive = (el) => {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'password' || type === 'hidden' || type === 'file') return true;
    const marker = `${el.name || ''} ${el.id || ''} ${el.getAttribute('autocomplete') || ''} ${el.getAttribute('aria-label') || ''} ${el.getAttribute('placeholder') || ''}`;
    return /password|passcode|token|secret|api[ _-]?key|authorization|otp|one[ _-]?time|cvv|cvc|security[ _-]?code|credit[ _-]?card|card[ _-]?number/i.test(marker);
  };
  const elements = [];
  const seen = new Set();
  let omitted = 0;
  const candidates = document.querySelectorAll('a,button,input,textarea,select,summary,[role],[contenteditable="true"],[onclick]');
  for (const el of candidates) {
    if (elements.length >= 200) break;
    if (seen.has(el)) continue;
    seen.add(el);
    if (!visible(el)) continue;
    if (sensitive(el)) { omitted += 1; continue; }
    const tag = el.tagName.toLowerCase();
    elements.push({
      refId: `e${elements.length + 1}`,
      role: roleOf(el),
      name: nameOf(el),
      tagName: tag,
      inputType: (el.getAttribute('type') || '').toLowerCase(),
      placeholder: norm(el.getAttribute('placeholder')),
      visible: true,
      enabled: !el.disabled && el.getAttribute('aria-disabled') !== 'true',
      editable: el.isContentEditable || ((tag === 'input' || tag === 'textarea') && !el.disabled && !el.readOnly) || tag === 'select',
      domPath: domPath(el),
    });
  }
  return {
    url: location.href,
    title: document.title,
    text: String(document.body?.innerText || '').slice(0, 12000),
    elements,
    omitted,
  };
})()"#;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BrowserElement {
    pub ref_id: String,
    pub role: String,
    pub name: String,
    pub tag_name: String,
    pub input_type: String,
    pub placeholder: String,
    pub visible: bool,
    pub enabled: bool,
    pub editable: bool,
    pub dom_path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BrowserSnapshot {
    pub snapshot_id: String,
    pub tab_id: String,
    /// 生成快照时的导航 ID；页面导航后旧快照不再可执行。
    pub navigation_id: String,
    pub url: String,
    pub title: String,
    pub captured_at: i64,
    pub generation: u64,
    pub text: String,
    pub elements: Vec<BrowserElement>,
    /// 因敏感字段被排除、未进入 Agent 上下文的元素数量。
    pub omitted: usize,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RawSnapshot {
    url: String,
    title: String,
    text: String,
    elements: Vec<BrowserElement>,
    omitted: usize,
}

impl BrowserSnapshot {
    pub fn element(&self, ref_id: &str) -> Option<&BrowserElement> {
        self.elements
            .iter()
            .find(|element| element.ref_id == ref_id)
    }
}

#[derive(Debug, Default)]
pub struct SnapshotStore {
    by_id: HashMap<String, BrowserSnapshot>,
    order: VecDeque<String>,
    latest_by_tab: HashMap<String, String>,
}

impl SnapshotStore {
    #[allow(clippy::wrong_self_convention)]
    pub fn from_raw(
        &mut self,
        tab_id: &str,
        generation: u64,
        navigation_id: &str,
        raw: &str,
    ) -> Result<BrowserSnapshot, String> {
        let parsed: RawSnapshot =
            serde_json::from_str(raw).map_err(|_| "页面返回了无法解析的快照数据".to_string())?;
        let snapshot = BrowserSnapshot {
            snapshot_id: new_id("s"),
            tab_id: tab_id.to_string(),
            navigation_id: navigation_id.to_string(),
            url: parsed.url,
            title: parsed.title,
            captured_at: now_ms(),
            generation,
            text: parsed.text,
            elements: parsed.elements,
            omitted: parsed.omitted,
        };
        self.insert(snapshot.clone());
        Ok(snapshot)
    }

    pub fn insert(&mut self, snapshot: BrowserSnapshot) {
        self.latest_by_tab
            .insert(snapshot.tab_id.clone(), snapshot.snapshot_id.clone());
        self.order.push_back(snapshot.snapshot_id.clone());
        self.by_id.insert(snapshot.snapshot_id.clone(), snapshot);
        self.prune();
    }

    pub fn get(&self, snapshot_id: &str) -> Option<&BrowserSnapshot> {
        self.by_id.get(snapshot_id)
    }

    pub fn invalidate_tab(&mut self, tab_id: &str) {
        self.latest_by_tab.remove(tab_id);
        self.by_id.retain(|_, snapshot| snapshot.tab_id != tab_id);
        self.order.retain(|id| self.by_id.contains_key(id));
    }

    fn prune(&mut self) {
        let now = now_ms();
        while let Some(id) = self.order.front().cloned() {
            let expired = self
                .by_id
                .get(&id)
                .map(|snapshot| now - snapshot.captured_at > SNAPSHOT_TTL_MS)
                .unwrap_or(true);
            let too_many = self
                .by_id
                .values()
                .filter(|snapshot| {
                    self.order
                        .iter()
                        .filter_map(|item| self.by_id.get(item))
                        .filter(|item| item.tab_id == snapshot.tab_id)
                        .count()
                        > MAX_SNAPSHOTS_PER_TAB
                })
                .count()
                > 0;
            if expired || too_many {
                self.order.pop_front();
                if let Some(snapshot) = self.by_id.remove(&id) {
                    if self.latest_by_tab.get(&snapshot.tab_id) == Some(&snapshot.snapshot_id) {
                        self.latest_by_tab.remove(&snapshot.tab_id);
                    }
                }
            } else {
                break;
            }
        }
    }
}

pub fn snapshot_script() -> &'static str {
    SNAPSHOT_SCRIPT
}

#[cfg(test)]
mod tests {
    use super::*;

    fn raw(payload: &str) -> String {
        format!(
            r#"{{"url":"https://example.com","title":"Example","text":"hello","omitted":1,"elements":[{{"refId":"e1","role":"button","name":"Sign in","tagName":"button","inputType":"","placeholder":"","visible":true,"enabled":true,"editable":false,"domPath":"body > button"}}]}}{payload}"#
        )
    }

    #[test]
    fn snapshot_store_assigns_ids_and_keeps_latest() {
        let mut store = SnapshotStore::default();
        let snapshot = store.from_raw("t1", 1, "nav1", &raw("")).unwrap();
        assert!(snapshot.snapshot_id.starts_with('s'));
        assert_eq!(snapshot.navigation_id, "nav1");
        assert_eq!(snapshot.elements.len(), 1);
        assert!(snapshot.element("e1").is_some());
    }

    #[test]
    fn invalidate_removes_tab_snapshots() {
        let mut store = SnapshotStore::default();
        let snapshot = store.from_raw("t1", 1, "nav1", &raw("")).unwrap();
        store.invalidate_tab("t1");
        assert!(store.get(&snapshot.snapshot_id).is_none());
    }
}
