//! BW-06-01：任务仓储。
//!
//! 任务随浏览器数据一起写入信封式 JSON Store（`tasks` 字段），复用既有的
//! 原子写入、备份与校验和机制，不引入第二套持久化。这里只做内存操作，
//! 落盘由调用方（BrowserManager::persist）负责。

use super::store::BrowserStore;
use super::task::BrowserTask;
use super::task_state::BrowserTaskStatus;

/// 本机保留的历史任务上限；超出时淘汰最旧的非活动任务。
const TASK_LIMIT: usize = 50;

pub fn insert(store: &mut BrowserStore, task: BrowserTask) {
    store.tasks.push(task);
    trim(store);
}

pub fn get<'a>(store: &'a BrowserStore, id: &str) -> Option<&'a BrowserTask> {
    store.tasks.iter().find(|task| task.id == id)
}

pub fn get_mut<'a>(store: &'a mut BrowserStore, id: &str) -> Option<&'a mut BrowserTask> {
    store.tasks.iter_mut().find(|task| task.id == id)
}

/// 按状态过滤 + 时间倒序返回克隆列表。
pub fn list(
    store: &BrowserStore,
    status: Option<BrowserTaskStatus>,
    limit: usize,
) -> Vec<BrowserTask> {
    let mut items: Vec<BrowserTask> = store
        .tasks
        .iter()
        .filter(|task| status.map(|want| task.status == want).unwrap_or(true))
        .cloned()
        .collect();
    items.sort_by_key(|task| std::cmp::Reverse(task.updated_at));
    items.truncate(limit.max(1));
    items
}

/// 占用执行槽位的任务（未落定、且不是等待人工输入的挂起态之外仍算活跃）。
pub fn active_count(store: &BrowserStore) -> usize {
    store
        .tasks
        .iter()
        .filter(|task| {
            matches!(
                task.status,
                BrowserTaskStatus::Created
                    | BrowserTaskStatus::Planning
                    | BrowserTaskStatus::Ready
                    | BrowserTaskStatus::Running
                    | BrowserTaskStatus::WaitingApproval
                    | BrowserTaskStatus::Recovering
            )
        })
        .count()
}

/// 应用重启后把中断的任务标记为 Recovering，交由执行器做恢复检查。
/// 返回被标记的任务 ID 列表。
pub fn mark_interrupted_for_recovery(store: &mut BrowserStore) -> Vec<String> {
    let mut recovered = Vec::new();
    for task in &mut store.tasks {
        if matches!(
            task.status,
            BrowserTaskStatus::Running | BrowserTaskStatus::WaitingApproval
        ) {
            // 两个状态到 Recovering 都是合法迁移，统一走 transition 保证 updated_at 刷新。
            if task.transition(BrowserTaskStatus::Recovering).is_ok() {
                recovered.push(task.id.clone());
            }
        }
    }
    recovered
}

fn trim(store: &mut BrowserStore) {
    if store.tasks.len() <= TASK_LIMIT {
        return;
    }
    // 从最旧开始淘汰已落定的任务，活动任务永不淘汰。
    let overflow = store.tasks.len() - TASK_LIMIT;
    let mut removed = 0usize;
    store.tasks.retain(|task| {
        if removed < overflow && task.status.is_terminal() {
            removed += 1;
            false
        } else {
            true
        }
    });
    // 活动任务太多时不强行裁剪。
    let _ = overflow;
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn task(id_hint: &str) -> BrowserTask {
        let mut task = BrowserTask::new(id_hint, "run_1", None, Default::default());
        task.steps
            .push(super::super::task_step::BrowserTaskStep::new(
                &task.id,
                1,
                "navigate",
                json!({"url": "https://example.com"}),
            ));
        task
    }

    #[test]
    fn insert_get_and_list_round_trip() {
        let mut store = BrowserStore::default();
        let created = task("g1");
        let id = created.id.clone();
        insert(&mut store, created);
        assert!(get(&store, &id).is_some());
        assert_eq!(list(&store, None, 10).len(), 1);
        get_mut(&mut store, &id).unwrap().goal = "changed".to_string();
        assert_eq!(get(&store, &id).unwrap().goal, "changed");
    }

    #[test]
    fn active_count_tracks_unsettled_tasks() {
        let mut store = BrowserStore::default();
        let running = task("g1");
        insert(&mut store, running);
        assert_eq!(active_count(&store), 1);
        let done = task("g2");
        insert(&mut store, done);
        // 新任务处于 Created，也算活跃。
        assert_eq!(active_count(&store), 2);
    }

    #[test]
    fn interrupted_tasks_are_marked_recovering() {
        let mut store = BrowserStore::default();
        let mut running = task("g1");
        running.status = BrowserTaskStatus::Running;
        let mut waiting = task("g2");
        waiting.status = BrowserTaskStatus::WaitingApproval;
        let mut done = task("g3");
        done.status = BrowserTaskStatus::Completed;
        insert(&mut store, running);
        insert(&mut store, waiting);
        insert(&mut store, done);
        let ids = mark_interrupted_for_recovery(&mut store);
        assert_eq!(ids.len(), 2);
        for id in &ids {
            assert_eq!(
                get(&store, id).unwrap().status,
                BrowserTaskStatus::Recovering
            );
        }
        let done = store
            .tasks
            .iter()
            .find(|task| task.status == BrowserTaskStatus::Completed)
            .unwrap();
        assert!(!ids.contains(&done.id));
    }

    #[test]
    fn trim_removes_oldest_terminal_tasks_only() {
        let mut store = BrowserStore::default();
        for index in 0..(TASK_LIMIT + 10) {
            let mut item = task(&format!("g{index}"));
            if index < 10 {
                item.status = BrowserTaskStatus::Completed;
            }
            store.tasks.push(item);
        }
        trim(&mut store);
        assert_eq!(store.tasks.len(), TASK_LIMIT);
        // 保留下来的都是未完成的任务。
        assert!(store.tasks.iter().all(|task| !task.status.is_terminal()));
    }
}
