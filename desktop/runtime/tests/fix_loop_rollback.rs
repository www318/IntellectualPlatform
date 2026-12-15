//! B03: exercise the same device patch and checked rollback as the desktop.
use ipx_local_runtime::{
    execute,
    tools::{history_dir, revert_file, revert_file_checked, LOCAL_APPLY_PATCH},
    Limits, Workspace,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

const TARGET: &str = "public/index.html";

fn patch(ws: &Workspace, args: &Value) -> String {
    execute(ws, LOCAL_APPLY_PATCH, args, &Limits::default()).unwrap()["backup"]
        .as_str()
        .unwrap()
        .to_owned()
}

fn scenario(before: &str, agent: &str, args: &Value, original: Option<(&str, &[u8])>) -> Value {
    let dir = tempfile::tempdir().unwrap();
    let ws = Workspace::open(dir.path()).unwrap();
    let file = dir.path().join(TARGET);
    fs::create_dir(file.parent().unwrap()).unwrap();
    fs::write(&file, before).unwrap();
    let token = if let Some((token, metadata)) = original {
        assert!(token.ends_with(".bak") && !token.contains(['/', '\\']));
        let history = history_dir(&ws);
        fs::create_dir_all(&history).unwrap();
        fs::write(history.join(token), before).unwrap();
        fs::write(history.join(format!("{token}.expectation.json")), metadata).unwrap();
        fs::write(&file, agent).unwrap();
        token.to_string()
    } else {
        patch(&ws, args)
    };
    assert_eq!(fs::read(&file).unwrap(), agent.as_bytes());
    let manual = format!("{agent}\n<!-- 人工保留 B03 -->\r\n");
    fs::write(&file, &manual).unwrap();
    let outcome = revert_file_checked(&ws, &token, TARGET).unwrap();
    assert_eq!(outcome["status"], "conflict");
    assert_eq!(outcome["reverted"], false);
    assert_eq!(outcome["before"], before);
    assert_eq!(outcome["agent"], agent);
    assert_eq!(outcome["current"], manual);
    assert!(revert_file(&ws, &token, TARGET).is_err());
    assert_eq!(fs::read(&file).unwrap(), manual.as_bytes());
    // Independent control: only an exact match may be restored.
    fs::write(&file, agent).unwrap();
    assert_eq!(
        revert_file_checked(&ws, &token, TARGET).unwrap()["reverted"],
        true
    );
    assert_eq!(fs::read(&file).unwrap(), before.as_bytes());
    assert_eq!(
        revert_file_checked(&ws, &token, TARGET).unwrap()["status"],
        "conflict"
    );
    json!({"conflict":true,"three_versions_verified":true,"manual_sha256":digest(manual.as_bytes()),"clean_restore":true,"repeat_blocked":true})
}

#[test]
fn patch_preserves_manual_edits() {
    scenario(
        "count = count;",
        "count = count - 1;",
        &json!({"path":TARGET,"edits":[{"old":"count = count;","new":"count = count - 1;"}]}),
        None,
    );
}

#[test]
fn consecutive_patches_keep_separate_restore_points() {
    let dir = tempfile::tempdir().unwrap();
    let ws = Workspace::open(dir.path()).unwrap();
    let target = dir.path().join("file.txt");
    fs::write(&target, "one").unwrap();
    let apply = |old: &str, new: &str| {
        patch(
            &ws,
            &json!({"path":"file.txt","edits":[{"old":old,"new":new}]}),
        )
    };
    let first = apply("one", "two");
    let second = apply("two", "three");
    assert_ne!(first, second);
    assert!(revert_file(&ws, &first, "file.txt").is_err());
    assert_eq!(fs::read_to_string(&target).unwrap(), "three");
    revert_file(&ws, &second, "file.txt").unwrap();
    assert_eq!(fs::read_to_string(&target).unwrap(), "two");
    revert_file(&ws, &first, "file.txt").unwrap();
    assert_eq!(fs::read_to_string(&target).unwrap(), "one");
}

#[test]
fn missing_or_corrupt_recovery_data_never_overwrites() {
    let dir = tempfile::tempdir().unwrap();
    let ws = Workspace::open(dir.path()).unwrap();
    let target = dir.path().join("file.txt");
    fs::write(&target, "original").unwrap();
    let token = patch(
        &ws,
        &json!({"path":"file.txt","edits":[{"old":"original","new":"changed"}]}),
    );
    let history = history_dir(&ws);
    let meta = history.join(format!("{token}.expectation.json"));
    let mut metadata: Value = serde_json::from_slice(&fs::read(&meta).unwrap()).unwrap();
    metadata["after_text"] = json!("other");
    fs::write(&meta, serde_json::to_vec(&metadata).unwrap()).unwrap();
    assert!(revert_file_checked(&ws, &token, "file.txt").is_err());
    metadata["after_text"] = json!("changed");
    fs::write(&meta, serde_json::to_vec(&metadata).unwrap()).unwrap();
    fs::write(history.join(&token), "corrupt").unwrap();
    assert!(revert_file_checked(&ws, &token, "file.txt").is_err());
    assert_eq!(fs::read_to_string(&target).unwrap(), "changed");
    fs::write(&target, "manual").unwrap();
    for data in ["{", "{}", r#"{"version":1,"target":"file.txt"}"#] {
        fs::write(&meta, data).unwrap();
        assert!(revert_file_checked(&ws, &token, "file.txt").is_err());
    }
    fs::remove_file(meta).unwrap();
    assert!(revert_file_checked(&ws, &token, "file.txt").is_err());
    assert_eq!(fs::read_to_string(target).unwrap(), "manual");
}

fn digest(content: &[u8]) -> String {
    format!("{:x}", Sha256::digest(content))
}

#[test]
#[ignore = "requires IPX_B03_EVIDENCE and original Coder backup"]
fn replay_delivery() {
    let source = std::env::var("IPX_B03_EVIDENCE").unwrap();
    let root = Path::new(&source);
    let read = |name: &str| -> Value {
        serde_json::from_slice(&fs::read(root.join(name)).unwrap()).unwrap()
    };
    let coder = read("fix-run.json");
    let delivery = &read("deliveries.json")[0];
    let tree = &read("worktrees.json")["fix"];
    let build = &delivery["build"];
    assert_eq!(delivery["status"], "passed");
    assert!(delivery["evidence"]
        .as_array()
        .unwrap()
        .contains(&json!(format!(
            "/api/agent/runs/{}",
            coder["id"].as_str().unwrap()
        ))));
    assert_eq!(coder["worktree_id"], tree["id"]);
    assert_eq!(tree["id"], build["worktreeId"]);
    let manifest = json!({"baseCommit":build["baseCommit"],"branch":build["branch"],"files":build["manifest"]["files"]});
    assert_eq!(
        digest(&serde_json::to_vec(&manifest).unwrap()),
        build["sha256"]
    );
    let step = coder["steps"]
        .as_array()
        .unwrap()
        .iter()
        .rev()
        .find(|s| s["tool_name"] == LOCAL_APPLY_PATCH && s["status"] == "completed")
        .unwrap();
    let args = &step["arguments"];
    assert_eq!(args["path"], TARGET);
    let token = step["result"]["backup"].as_str().unwrap();
    assert!(token.ends_with(".bak") && !token.contains(['/', '\\']));
    let original = Workspace::open(tree["path"].as_str().unwrap()).unwrap();
    let history = history_dir(&original);
    let before = fs::read_to_string(history.join(token)).unwrap();
    let sidecar = fs::read(history.join(format!("{token}.expectation.json"))).unwrap();
    let agent = fs::read_to_string(root.join("fixed-public-index.html")).unwrap();
    let change = &delivery["changes"][0];
    assert_eq!(change["path"], TARGET);
    assert_eq!(digest(before.as_bytes()), change["beforeSha256"]);
    assert_eq!(digest(agent.as_bytes()), change["afterSha256"]);
    assert_eq!(
        manifest["files"],
        json!([{"path":TARGET,"bytes":agent.len(),"sha256":change["afterSha256"]}])
    );
    let legacy = scenario(&before, &agent, args, Some((token, &sidecar)));
    let replay = scenario(&before, &agent, args, None);
    assert_eq!(legacy, replay);
    println!(
        "B03 {}",
        json!({"team_run":delivery["run_id"],"coder":coder["id"],"attempt":delivery["id"],"build":build["sha256"],"before":change["beforeSha256"],"after":change["afterSha256"],"original_copy":legacy,"replayed_patch":replay})
    );
}
