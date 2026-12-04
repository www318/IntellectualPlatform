//! 统一浏览器事件路由与导航代际校验（BW-01 + BW-09-03）。
//!
//! Wry 的页面加载事件不携带导航 ID，无法直接把事件关联到某一次导航。这里用
//! 「最近启动地址队列」做代际判定，并把每个事件的归属结论显式分成三类：
//!
//! * `Current`：能可靠归属到当前/在途导航（地址或 navigation_id 匹配）。
//! * `Stale`：明确属于更早的导航（命中地址队列或 navigation_id 不匹配）——丢弃。
//! * `Unknown`：既不在已知队列、也不是当前导航。**默认不覆盖可信状态**：
//!   只有在途导航的终点（典型是重定向落点）才按启发式接受并标记为待确认，
//!   空闲状态下收到的未知完成事件、以及导航 ID 匹配但地址不一致的标题事件，
//!   一律丢弃并计入一致性告警。
//!
//! 每个事件都会写入导航时间线（环形）与迟到/未知统计，供 UI 与审计追踪；
//! 统计只做观测，不改变既有 `event_sequence` 语义。

use std::collections::VecDeque;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use super::core::TabRuntime;
use super::store::now_ms;
use super::url_policy::same_document;

/// 用于识别迟到事件的地址队列长度。
const RECENT_STARTS_LIMIT: usize = 8;
/// 导航时间线保留的事件条数。
const NAV_TIMELINE_LIMIT: usize = 32;

/// 导航发起者。决定使用哪一套 URL 安全策略。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Actor {
    #[default]
    User,
    Agent,
}

impl Actor {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::User => "user",
            Self::Agent => "agent",
        }
    }
}

/// 事件归属结论（BW-09-03）。只有 `Current` 可以无条件修改可信状态。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Attribution {
    /// 可靠归属到当前/在途导航。
    Current,
    /// 属于更早的导航（迟到事件）。
    Stale,
    /// 无法可靠归属。
    Unknown,
}

impl Attribution {
    /// 序列化已由 serde 的 camelCase 负责；这里保留字符串形式供日志与审计使用。
    #[allow(dead_code)]
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Current => "current",
            Self::Stale => "stale",
            Self::Unknown => "unknown",
        }
    }
}

/// 导航事件完整性统计（BW-09-03）。只做观测与排障，不影响状态机。
#[derive(Debug, Clone, Copy, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NavigationStats {
    /// 可靠归属并被应用的事件数。
    pub applied: u64,
    /// 因属于旧导航被丢弃的迟到事件数。
    pub stale_dropped: u64,
    /// 无法归属的事件数（含被接受的待确认事件）。
    pub unknown: u64,
    /// 无法归属且被拒绝（未覆盖可信状态）的事件数。
    pub unknown_dropped: u64,
    /// 一致性告警：事件流与本地状态出现无法自洽的分歧。
    pub consistency_warnings: u64,
}

/// 导航事件时间线条目（环形，最多 NAV_TIMELINE_LIMIT 条）。
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NavTimelineEntry {
    /// 应用后的 tab.event_sequence（未应用的事件取应用前的值）。
    pub sequence: u64,
    /// started / completed / title。
    pub kind: &'static str,
    pub url: String,
    pub navigation_id: String,
    pub attribution: Attribution,
    /// 事件是否真的修改了状态。
    pub applied: bool,
    pub at: i64,
}

/// 统一事件模型。所有 WebView 事件先转成它，再交给 [`apply`] 更新状态。
#[derive(Debug, Clone)]
pub enum BrowserEvent {
    NavigationStarted {
        url: String,
    },
    NavigationCompleted {
        url: String,
    },
    TitleChanged {
        navigation_id: String,
        url: String,
        title: String,
    },
}

/// 事件应用结果。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Applied {
    /// 事件是否被接受并修改了状态。
    pub accepted: bool,
    /// 事件是否因导航代际不匹配被丢弃。
    pub stale: bool,
    /// 本次事件是否开启了一次新导航（调用方需要失效快照）。
    pub navigation_started: bool,
    /// 归属结论（BW-09-03）。
    pub attribution: Attribution,
}

impl Applied {
    fn accepted(attribution: Attribution) -> Self {
        Self {
            accepted: true,
            stale: false,
            navigation_started: false,
            attribution,
        }
    }

    fn started() -> Self {
        Self {
            accepted: true,
            stale: false,
            navigation_started: true,
            attribution: Attribution::Current,
        }
    }

    fn stale() -> Self {
        Self {
            accepted: false,
            stale: true,
            navigation_started: false,
            attribution: Attribution::Stale,
        }
    }

    /// 无法归属且拒绝覆盖可信状态。
    fn unknown_dropped() -> Self {
        Self {
            accepted: false,
            stale: false,
            navigation_started: false,
            attribution: Attribution::Unknown,
        }
    }
}

pub fn apply(tab: &mut TabRuntime, event: BrowserEvent) -> Applied {
    let (kind, url) = match &event {
        BrowserEvent::NavigationStarted { url } => ("started", url.clone()),
        BrowserEvent::NavigationCompleted { url } => ("completed", url.clone()),
        BrowserEvent::TitleChanged { url, .. } => ("title", url.clone()),
    };
    let applied = match event {
        BrowserEvent::NavigationStarted { url } => started(tab, &url),
        BrowserEvent::NavigationCompleted { url } => completed(tab, &url),
        BrowserEvent::TitleChanged {
            navigation_id,
            url,
            title,
        } => title_changed(tab, &navigation_id, &url, &title),
    };
    record(tab, kind, &url, applied);
    applied
}

/// 记录时间线与统计（不改变状态机）。
fn record(tab: &mut TabRuntime, kind: &'static str, url: &str, applied: Applied) {
    let stats = &mut tab.nav_stats;
    match applied.attribution {
        Attribution::Current => {
            if applied.accepted {
                stats.applied += 1;
            }
        }
        Attribution::Stale => stats.stale_dropped += 1,
        Attribution::Unknown => {
            stats.unknown += 1;
            if applied.accepted {
                // 在途导航的未知终点（重定向落点）：按启发式接受但保持待确认。
                stats.applied += 1;
            } else {
                stats.unknown_dropped += 1;
                stats.consistency_warnings += 1;
            }
        }
    }
    tab.nav_timeline.push_back(NavTimelineEntry {
        sequence: tab.event_sequence,
        kind,
        url: url.to_string(),
        navigation_id: tab.navigation_id.clone(),
        attribution: applied.attribution,
        applied: applied.accepted,
        at: now_ms(),
    });
    while tab.nav_timeline.len() > NAV_TIMELINE_LIMIT {
        tab.nav_timeline.pop_front();
    }
}

fn started(tab: &mut TabRuntime, url: &str) -> Applied {
    let matches_pending = tab
        .pending_url
        .as_deref()
        .map(|pending| same_document(pending, url))
        .unwrap_or(false);
    if matches_pending || tab.last_started_url == url {
        // 显式导航已经登记过这次导航，或页面内跳转回到同一地址。
        tab.meta.url = url.to_string();
        tab.meta.loading = true;
        tab.url_confirmed = true;
        tab.event_sequence += 1;
        Applied::accepted(Attribution::Current)
    } else {
        // 页面内链接、表单提交、服务器重定向等非显式导航：开启新导航，
        // 并继承标签当前的 Actor（Agent 控制的标签继续保持严格策略）。
        let actor = tab.actor;
        tab.begin_navigation(url, actor);
        Applied::started()
    }
}

fn completed(tab: &mut TabRuntime, url: &str) -> Applied {
    let matches_current = tab
        .pending_url
        .as_deref()
        .map(|pending| same_document(pending, url))
        .unwrap_or(false)
        || tab.last_started_url == url;
    if matches_current {
        // 能归属到本次导航：可信。
        tab.meta.loading = false;
        tab.meta.url = url.to_string();
        tab.pending_url = None;
        tab.url_confirmed = true;
        tab.event_sequence += 1;
        tab.record_history(url);
        tab.refresh_flags();
        return Applied::accepted(Attribution::Current);
    }
    let older = tab
        .recent_starts
        .iter()
        .any(|item| item == url || same_document(item, url));
    if older {
        // A 还没完成就开始了 B，随后 A 的完成事件迟到：丢弃，避免地址栏回退。
        return Applied::stale();
    }
    if !tab.meta.loading && tab.url_confirmed {
        // 没有在途导航，却收到未知地址的完成事件：无法归属。拒绝覆盖已确认的
        // 当前状态，只记统计与一致性告警——不让地址栏为了「看起来同步」而回退。
        return Applied::unknown_dropped();
    }
    // 在途导航的终点（通常是服务器重定向落点）：没有对应的 Started 事件。
    // 按启发式接受，但保持待确认，由前端 URL 轮询或下一次导航事件转正。
    tab.meta.loading = false;
    tab.meta.url = url.to_string();
    tab.pending_url = None;
    tab.url_confirmed = false;
    tab.event_sequence += 1;
    tab.record_history(url);
    tab.refresh_flags();
    Applied::accepted(Attribution::Unknown)
}

fn title_changed(tab: &mut TabRuntime, navigation_id: &str, url: &str, title: &str) -> Applied {
    if tab.navigation_id != navigation_id {
        // 旧导航的标题回调：不能覆盖当前页面标题。
        return Applied::stale();
    }
    if !same_document(&tab.meta.url, url) {
        // 导航 ID 匹配但地址不一致：无法确认是同一页面，不覆盖标题。
        return Applied::unknown_dropped();
    }
    tab.meta.title = if title.is_empty() {
        url.to_string()
    } else {
        title.to_string()
    };
    tab.event_sequence += 1;
    Applied::accepted(Attribution::Current)
}

/// 记录一次新的导航（显式导航或页面内跳转）。
pub fn push_recent_start(queue: &mut VecDeque<String>, url: &str) {
    queue.retain(|item| item != url);
    queue.push_back(url.to_string());
    while queue.len() > RECENT_STARTS_LIMIT {
        queue.pop_front();
    }
}

/// 导航完整性快照（BW-09-03）：统计 + 时间线 + 当前代际。
pub fn integrity(tab: &TabRuntime) -> Value {
    json!({
        "tabId": tab.meta.id,
        "generation": tab.generation,
        "navigationId": tab.navigation_id,
        "navStartedAt": tab.nav_started_at,
        "url": tab.meta.url,
        "urlConfirmed": tab.url_confirmed,
        "pendingUrl": tab.pending_url,
        "eventSequence": tab.event_sequence,
        "stats": tab.nav_stats,
        "timeline": tab.nav_timeline,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser::core::BrowserTab;
    use crate::browser::store::now_ms;

    fn tab() -> TabRuntime {
        TabRuntime {
            meta: BrowserTab {
                id: "t1".into(),
                url: String::new(),
                title: String::new(),
                loading: false,
                can_go_back: false,
                can_go_forward: false,
                is_active: true,
                is_pinned: false,
                created_at: now_ms(),
            },
            webview: None,
            history: Vec::new(),
            index: -1,
            generation: 0,
            navigation_id: String::new(),
            nav_started_at: 0,
            url_confirmed: true,
            pending_url: None,
            last_started_url: String::new(),
            recent_starts: VecDeque::new(),
            event_sequence: 0,
            actor: Actor::User,
            crashed: false,
            pending_history: None,
            bounds: (0.0, 0.0, 1.0, 1.0),
            nav_stats: NavigationStats::default(),
            nav_timeline: VecDeque::new(),
        }
    }

    #[test]
    fn late_completion_from_previous_navigation_is_dropped() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://b.com".into(),
            },
        );
        let late = apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://a.com".into(),
            },
        );
        assert!(late.stale);
        assert!(!late.accepted);
        assert_eq!(late.attribution, Attribution::Stale);
        assert_eq!(tab.meta.url, "https://b.com");
        assert!(tab.meta.loading);
        assert_eq!(tab.nav_stats.stale_dropped, 1);

        let done = apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://b.com".into(),
            },
        );
        assert!(done.accepted);
        assert_eq!(done.attribution, Attribution::Current);
        assert!(!tab.meta.loading);
        assert_eq!(tab.history, vec!["https://b.com"]);
    }

    #[test]
    fn redirect_target_without_started_event_is_accepted() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "http://example.com".into(),
            },
        );
        let done = apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://example.com/home".into(),
            },
        );
        assert!(done.accepted);
        assert_eq!(done.attribution, Attribution::Unknown);
        assert_eq!(tab.meta.url, "https://example.com/home");
        assert!(!tab.meta.loading);
        // 无法归属到 Started 的完成事件进入待确认状态，而不是伪装成可信导航。
        assert!(!tab.url_confirmed);
        assert_eq!(tab.nav_stats.unknown, 1);
        assert_eq!(tab.nav_stats.unknown_dropped, 0);
    }

    #[test]
    fn attributable_completion_confirms_url() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://a.com".into(),
            },
        );
        assert!(tab.url_confirmed);
    }

    #[test]
    fn stray_completion_while_idle_never_overwrites_confirmed_url() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://a.com".into(),
            },
        );
        assert!(!tab.meta.loading);
        assert!(tab.url_confirmed);

        // 空闲状态下收到未知地址的完成事件：无法归属，拒绝覆盖并记一致性告警。
        let stray = apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://evil.example".into(),
            },
        );
        assert!(!stray.accepted);
        assert!(!stray.stale);
        assert_eq!(stray.attribution, Attribution::Unknown);
        assert_eq!(tab.meta.url, "https://a.com");
        assert!(tab.url_confirmed);
        assert_eq!(tab.nav_stats.unknown_dropped, 1);
        assert_eq!(tab.nav_stats.consistency_warnings, 1);
    }

    #[test]
    fn stale_title_callback_cannot_overwrite_current_page() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        let old_nav = tab.navigation_id.clone();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://b.com".into(),
            },
        );
        let applied = apply(
            &mut tab,
            BrowserEvent::TitleChanged {
                navigation_id: old_nav,
                url: "https://a.com".into(),
                title: "A".into(),
            },
        );
        assert!(applied.stale);
        assert_eq!(applied.attribution, Attribution::Stale);
        assert_eq!(tab.meta.title, "");
    }

    #[test]
    fn title_with_matching_nav_but_foreign_url_is_unknown_dropped() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        apply(
            &mut tab,
            BrowserEvent::NavigationCompleted {
                url: "https://a.com".into(),
            },
        );
        let nav = tab.navigation_id.clone();
        let applied = apply(
            &mut tab,
            BrowserEvent::TitleChanged {
                navigation_id: nav,
                url: "https://other.example".into(),
                title: "Other".into(),
            },
        );
        assert!(!applied.accepted);
        assert_eq!(applied.attribution, Attribution::Unknown);
        // 标题保持原值（空），没有被外来地址的回调覆盖。
        assert_eq!(tab.meta.title, "");
        assert_eq!(tab.nav_stats.consistency_warnings, 1);
    }

    #[test]
    fn current_navigation_title_is_applied() {
        let mut tab = tab();
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com".into(),
            },
        );
        let nav = tab.navigation_id.clone();
        let applied = apply(
            &mut tab,
            BrowserEvent::TitleChanged {
                navigation_id: nav,
                url: "https://a.com".into(),
                title: "Example".into(),
            },
        );
        assert!(applied.accepted);
        assert_eq!(tab.meta.title, "Example");
    }

    #[test]
    fn timeline_records_attribution_and_is_bounded() {
        let mut tab = tab();
        for index in 0..(NAV_TIMELINE_LIMIT + 5) {
            apply(
                &mut tab,
                BrowserEvent::NavigationStarted {
                    url: format!("https://a{index}.com"),
                },
            );
        }
        assert_eq!(tab.nav_timeline.len(), NAV_TIMELINE_LIMIT);
        let last = tab.nav_timeline.back().unwrap();
        assert_eq!(last.kind, "started");
        assert_eq!(last.attribution, Attribution::Current);
        assert!(last.applied);
        let snapshot = integrity(&tab);
        assert_eq!(snapshot["tabId"], "t1");
        assert!(snapshot["timeline"].as_array().unwrap().len() <= NAV_TIMELINE_LIMIT);
        assert_eq!(
            snapshot["stats"]["applied"],
            (NAV_TIMELINE_LIMIT + 5) as u64
        );
    }

    #[test]
    fn agent_actor_is_inherited_by_in_page_navigation() {
        let mut tab = tab();
        tab.begin_navigation("https://a.com", Actor::Agent);
        apply(
            &mut tab,
            BrowserEvent::NavigationStarted {
                url: "https://a.com/next".into(),
            },
        );
        assert_eq!(tab.actor, Actor::Agent);
    }
}
