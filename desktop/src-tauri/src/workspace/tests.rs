use super::*;

fn setup() -> (tempfile::TempDir, Workspace) {
    let dir = tempfile::tempdir().unwrap();
    fs::create_dir(dir.path().join("docs")).unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    fs::write(dir.path().join("docs/guide.md"), "guide").unwrap();
    let workspace = Workspace::open(dir.path()).unwrap();
    (dir, workspace)
}

fn init_repo(dir: &Path) {
    let run = |args: &[&str]| {
        let output = Command::new("git")
            .arg("-C")
            .arg(dir)
            .args(args)
            .env("GIT_TERMINAL_PROMPT", "0")
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "git {args:?} failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    };
    run(&["init", "-q", "-b", "main"]);
    run(&["config", "user.email", "desktop@example.test"]);
    run(&["config", "user.name", "Desktop Test"]);
    run(&["add", "-A"]);
    run(&["commit", "-qm", "initial"]);
}

#[test]
fn repository_identity_is_transport_neutral_and_removes_credentials() {
    let https = normalise_repository_url(
        "https://build-user:secret-token@GitHub.com/www318/IntellectualPlatform.git",
    )
    .unwrap();
    let ssh_url = normalise_repository_url("ssh://git@github.com/www318/IntellectualPlatform.git").unwrap();
    let scp = normalise_repository_url("git@github.com:www318/IntellectualPlatform.git").unwrap();

    assert_eq!(https.0, "https://github.com/www318/IntellectualPlatform");
    assert!(!https.0.contains("secret-token"));
    assert_eq!(https.1, "github.com/www318/IntellectualPlatform");
    assert_eq!(ssh_url.1, https.1);
    assert_eq!(scp.1, https.1);
    assert_eq!(scp.0, "ssh://github.com/www318/IntellectualPlatform");
}

#[test]
fn local_repository_identity_is_stable_for_the_same_canonical_path() {
    let path = Path::new("/tmp/ipx-project");
    assert_eq!(local_repository_identity(path), local_repository_identity(path));
    assert_eq!(local_repository_identity(path).len(), 22);
}

#[tokio::test]
async fn repository_inspection_returns_canonical_root_and_redacted_remote() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "hello").unwrap();
    init_repo(dir.path());
    let output = Command::new("git")
        .arg("-C")
        .arg(dir.path())
        .args([
            "remote",
            "add",
            "origin",
            "https://build-user:secret-token@GitHub.com/www318/IntellectualPlatform.git",
        ])
        .output()
        .unwrap();
    assert!(output.status.success());

    let inspected = project_repository_inspect(dir.path().display().to_string())
        .await
        .unwrap();
    assert_eq!(inspected.git_root, dir.path().canonicalize().unwrap().display().to_string());
    assert_eq!(inspected.repository_url.as_deref(), Some("https://github.com/www318/IntellectualPlatform"));
    assert_eq!(inspected.repository_identity, "github.com/www318/IntellectualPlatform");
    assert_eq!(inspected.current_branch, "main");
    assert_eq!(inspected.default_branch, "main");
    assert!(inspected.clean);
    assert!(!inspected.repository_url.unwrap().contains("secret-token"));
}

#[tokio::test]
async fn repository_inspection_does_not_send_local_path_as_identity() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "hello").unwrap();
    init_repo(dir.path());

    let inspected = project_repository_inspect(dir.path().display().to_string())
        .await
        .unwrap();
    assert!(inspected.repository_url.is_none());
    assert!(inspected.repository_identity.starts_with("local:"));
    assert!(!inspected.repository_identity.contains(&dir.path().display().to_string()));
}

#[test]
fn refuses_to_escape_the_workspace_on_write() {
    let (dir, workspace) = setup();
    for path in ["../outside.txt", "/tmp/outside.txt"] {
        assert!(resolve_for_write(&workspace, path).is_err(), "{path}");
    }
    fs::create_dir(dir.path().join("escape")).unwrap();
    let outside = tempfile::tempdir().unwrap();
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(outside.path(), dir.path().join("escape/link")).unwrap();
        assert!(resolve_for_write(&workspace, "escape/link/new.txt").is_err());
    }
}

/// 读侧与写侧必须是同一套边界：绝对路径、`..` 与符号链接逃逸都要在读取前拒绝。
#[test]
fn refuses_to_escape_the_workspace_on_read() {
    let (dir, workspace) = setup();
    let outside = tempfile::tempdir().unwrap();
    fs::write(outside.path().join("secret.txt"), "leak").unwrap();
    for path in ["../secret.txt", "/etc/passwd", "docs/../../secret.txt"] {
        assert!(read_file(&workspace, path).is_err(), "{path}");
    }
    assert!(list_entries(&workspace, "..").is_err());
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(outside.path(), dir.path().join("escape-read")).unwrap();
        assert!(read_file(&workspace, "escape-read/secret.txt").is_err());
        // 目录树也不能顺着链接走出去
        assert!(list_entries(&workspace, "escape-read").is_err());
    }
}

#[test]
fn writes_and_reads_inside_the_workspace() {
    let (_dir, workspace) = setup();
    write_file(&workspace, "docs/new.md", "fresh").unwrap();
    let content = read_file(&workspace, "docs/new.md").unwrap();
    assert_eq!(content.content.as_deref(), Some("fresh"));
    assert_eq!(content.bytes, 5);
}

#[test]
fn creates_files_and_directories() {
    let (_dir, workspace) = setup();
    create_path(&workspace, "notes", "dir").unwrap();
    create_path(&workspace, "notes/today.md", "file").unwrap();
    assert!(create_path(&workspace, "notes/today.md", "file").is_err());
    assert!(create_path(&workspace, "..", "dir").is_err());
}

#[test]
fn lists_directories_first_and_hides_git() {
    let (dir, workspace) = setup();
    fs::create_dir(dir.path().join(".git")).unwrap();
    let entries = list_entries(&workspace, "").unwrap();
    assert_eq!(entries[0].name, "docs");
    assert_eq!(entries[0].kind, "dir");
    assert!(entries.iter().all(|entry| entry.name != ".git"));
    assert!(entries.iter().any(|entry| entry.name == "readme.md"));
}

#[test]
fn searches_by_name_and_skips_noise_directories() {
    let (dir, workspace) = setup();
    fs::create_dir(dir.path().join("node_modules")).unwrap();
    fs::write(dir.path().join("node_modules/guide.md"), "ignored").unwrap();
    let hits = search(&workspace, "guide");
    assert_eq!(hits.len(), 1);
    assert_eq!(hits[0].path, "docs/guide.md");
}

#[test]
fn renames_and_deletes_within_the_workspace() {
    let (dir, workspace) = setup();
    rename_path(&workspace, "readme.md", "docs/readme.md").unwrap();
    assert!(!dir.path().join("readme.md").exists());
    assert!(dir.path().join("docs/readme.md").exists());
    assert!(rename_path(&workspace, "", "renamed").is_err());
    assert!(rename_path(&workspace, "docs/readme.md", "docs/guide.md").is_err());

    delete_path(&workspace, "docs/readme.md").unwrap();
    assert!(!dir.path().join("docs/readme.md").exists());
    assert!(delete_path(&workspace, "").is_err());
    assert!(delete_path(&workspace, "../outside").is_err());
}

#[test]
fn git_stage_discard_and_branch_round_trip() {
    let (dir, _) = setup();
    let run = |args: &[&str]| {
        Command::new("git")
            .arg("-C")
            .arg(dir.path())
            .args(args)
            .env("GIT_TERMINAL_PROMPT", "0")
            .output()
            .unwrap()
    };
    assert!(run(&["init", "-q", "-b", "main"]).status.success());
    assert!(run(&["config", "user.email", "desktop@example.test"])
        .status
        .success());
    assert!(run(&["config", "user.name", "Desktop Test"])
        .status
        .success());
    assert!(run(&["add", "-A"]).status.success());
    assert!(run(&["commit", "-qm", "initial"]).status.success());
    assert!(run(&["checkout", "-qb", "feature"]).status.success());

    let workspace = Workspace::open(dir.path()).unwrap();

    // 修改后丢弃：内容回到 HEAD。
    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    let status = git_status(&workspace).unwrap().unwrap();
    assert_eq!(status.files.len(), 1);
    assert!(!status.files[0].staged);
    assert!(git_discard(&workspace, "readme.md").unwrap().clean);
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# hello"
    );

    // 未跟踪文件丢弃：文件被删除。
    fs::write(dir.path().join("draft.md"), "draft").unwrap();
    assert!(git_discard(&workspace, "draft.md").unwrap().clean);
    assert!(!dir.path().join("draft.md").exists());

    // 已暂存的修改拒绝丢弃。
    fs::write(dir.path().join("readme.md"), "# staged").unwrap();
    let status = git_stage(&workspace, "readme.md").unwrap();
    let file = status
        .files
        .iter()
        .find(|file| file.path == "readme.md")
        .unwrap();
    assert!(file.staged);
    assert!(matches!(
        git_discard(&workspace, "readme.md"),
        Err(FsError::StillStaged(_))
    ));

    // 分支列表与切换。
    let branches = git_branches(&workspace).unwrap();
    let names = branches
        .iter()
        .map(|branch| branch.name.as_str())
        .collect::<Vec<_>>();
    assert!(names.contains(&"feature"));
    assert!(names.contains(&"main"));
    assert!(branches
        .iter()
        .any(|branch| branch.current && branch.name == "feature"));
    assert_eq!(git_checkout(&workspace, "main").unwrap().branch, "main");
    assert!(git_checkout(&workspace, "-x").is_err());
}

#[test]
fn checkout_preview_flags_conflicting_and_untracked_files() {
    let (dir, _) = setup();
    let run = |args: &[&str]| {
        Command::new("git")
            .arg("-C")
            .arg(dir.path())
            .args(args)
            .env("GIT_TERMINAL_PROMPT", "0")
            .output()
            .unwrap()
    };
    assert!(run(&["init", "-q", "-b", "main"]).status.success());
    assert!(run(&["config", "user.email", "desktop@example.test"])
        .status
        .success());
    assert!(run(&["config", "user.name", "Desktop Test"])
        .status
        .success());
    assert!(run(&["add", "-A"]).status.success());
    assert!(run(&["commit", "-qm", "initial"]).status.success());
    assert!(run(&["checkout", "-q", "-b", "feature"]).status.success());
    fs::write(dir.path().join("readme.md"), "# feature").unwrap();
    fs::write(dir.path().join("draft.md"), "feature draft").unwrap();
    assert!(run(&["add", "-A"]).status.success());
    assert!(run(&["commit", "-qm", "feature"]).status.success());
    assert!(run(&["checkout", "-q", "main"]).status.success());

    let workspace = Workspace::open(dir.path()).unwrap();
    fs::write(dir.path().join("readme.md"), "# local").unwrap();
    fs::write(dir.path().join("docs/guide.md"), "# local guide").unwrap();
    let preview = git_checkout_preview(&workspace, "feature").unwrap();
    assert_eq!(preview.conflicts, vec!["readme.md".to_string()]);
    assert!(preview.untracked.is_empty());

    fs::write(dir.path().join("draft.md"), "local draft").unwrap();
    let preview = git_checkout_preview(&workspace, "feature").unwrap();
    assert_eq!(preview.untracked, vec!["draft.md".to_string()]);
    assert!(git_checkout_preview(&workspace, "missing").is_err());
}

#[test]
fn checkout_preview_blocks_branch_checked_out_in_another_worktree() {
    let (dir, _) = setup();
    init_repo(dir.path());

    let other = tempfile::tempdir().unwrap();
    let other_path = other.path().join("feature-wt");
    let output = Command::new("git")
        .arg("-C")
        .arg(dir.path())
        .args(["worktree", "add", "-q", "-b", "feature"])
        .arg(&other_path)
        .env("GIT_TERMINAL_PROMPT", "0")
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "git worktree add failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );

    let workspace = Workspace::open(dir.path()).unwrap();
    let preview = git_checkout_preview(&workspace, "feature").unwrap();
    let expected = fs::canonicalize(&other_path).unwrap();
    assert_eq!(
        preview.worktree.as_deref().map(Path::new),
        Some(expected.as_path())
    );
    assert!(git_checkout(&workspace, "feature").is_err());
}

#[test]
fn git_stash_round_trip_includes_untracked_files() {
    let (dir, _) = setup();
    let run = |args: &[&str]| {
        Command::new("git")
            .arg("-C")
            .arg(dir.path())
            .args(args)
            .env("GIT_TERMINAL_PROMPT", "0")
            .output()
            .unwrap()
    };
    assert!(run(&["init", "-q", "-b", "main"]).status.success());
    assert!(run(&["config", "user.email", "desktop@example.test"])
        .status
        .success());
    assert!(run(&["config", "user.name", "Desktop Test"])
        .status
        .success());
    assert!(run(&["add", "-A"]).status.success());
    assert!(run(&["commit", "-qm", "initial"]).status.success());

    let workspace = Workspace::open(dir.path()).unwrap();
    fs::write(dir.path().join("readme.md"), "# stashed").unwrap();
    fs::write(dir.path().join("draft.md"), "draft").unwrap();

    let status = git_stash_push(&workspace, "desktop stash").unwrap();
    assert!(status.clean);
    let stashes = git_stash_list(&workspace).unwrap();
    assert_eq!(stashes.len(), 1);
    assert_eq!(stashes[0].index, 0);
    assert!(stashes[0].message.contains("desktop stash"));

    let patch = git_stash_show(&workspace, 0).unwrap();
    assert!(patch.contains("readme.md"));

    let restored = git_stash_pop(&workspace, 0).unwrap();
    assert_eq!(restored.files.len(), 2);
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# stashed"
    );
    assert!(dir.path().join("draft.md").exists());
    assert!(git_stash_list(&workspace).unwrap().is_empty());
    assert!(git_stash_pop(&workspace, 0).is_err());

    git_stash_push(&workspace, "to drop").unwrap();
    let remaining = git_stash_drop(&workspace, 0).unwrap();
    assert!(remaining.is_empty());
}

#[test]
fn parses_stash_list_and_rejects_malformed_entries() {
    let stashes = parse_stash_list(
        b"stash@{0}\0On main: desktop stash\nstash@{1}\0WIP on feature\nnot-a-stash\0ignored\n",
    );
    assert_eq!(stashes.len(), 2);
    assert_eq!(stashes[0].index, 0);
    assert_eq!(stashes[0].message, "On main: desktop stash");
    assert_eq!(stashes[1].reference, "stash@{1}");
}

#[test]
fn parses_porcelain_status_including_untracked_and_renames() {
    let files =
        parse_status_output(b" M src/app.ts\0?? docs/new.md\0R  src/renamed.ts\0src/old.ts\0");
    assert_eq!(files.len(), 3);
    assert_eq!(files[0].path, "src/app.ts");
    assert_eq!(files[0].status, "modified");
    assert!(!files[0].staged);
    assert_eq!(files[1].status, "untracked");
    assert_eq!(files[2].status, "renamed");
    assert_eq!(files[2].from.as_deref(), Some("src/old.ts"));
}

#[test]
fn reads_binary_files_without_text() {
    let (dir, workspace) = setup();
    fs::write(dir.path().join("blob.bin"), [0xff, 0xfe, 0x00, 0x01]).unwrap();
    let content = read_file(&workspace, "blob.bin").unwrap();
    assert!(content.binary);
    assert!(content.content.is_none());
    assert!(content.preview.is_none());
}

#[test]
fn read_file_previews_images_but_not_other_binaries() {
    let (dir, workspace) = setup();
    let png = [0x89u8, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a, 0x00];
    fs::write(dir.path().join("icon.png"), png).unwrap();
    let image = read_file(&workspace, "icon.png").unwrap();
    assert!(image.binary);
    assert_eq!(image.bytes, png.len() as u64);
    assert!(image
        .preview
        .as_deref()
        .is_some_and(|preview| preview.starts_with("data:image/png;base64,")));

    fs::write(
        dir.path().join("bundle.zip"),
        [0x50, 0x4b, 0x03, 0x04, 0x00],
    )
    .unwrap();
    let archive = read_file(&workspace, "bundle.zip").unwrap();
    assert!(archive.binary);
    assert!(archive.preview.is_none());
}

#[test]
fn previews_images_but_not_other_binary_files() {
    let (dir, workspace) = setup();
    let png = [0x89u8, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a, 0x00];
    fs::write(dir.path().join("icon.png"), png).unwrap();
    let image = inspect_working_tree(&workspace, "icon.png");
    assert!(image.binary);
    assert_eq!(image.size, Some(png.len() as u64));
    assert!(image
        .preview
        .as_deref()
        .is_some_and(|preview| preview.starts_with("data:image/png;base64,")));

    let archive = inspect_blob("bundle.zip", Some(vec![0x50, 0x4b, 0x03, 0x04, 0x00]));
    assert!(archive.binary);
    assert_eq!(archive.size, Some(5));
    assert!(archive.preview.is_none());
    assert!(inspect_blob("readme.md", None).size.is_none());
}

#[test]
fn git_requires_an_existing_repository_root() {
    let (_dir, workspace) = setup();
    assert!(git_status(&workspace).unwrap().is_none());
    assert!(matches!(
        git_commit(&workspace, "test"),
        Err(FsError::NotGitRepository)
    ));
}

#[test]
fn git_status_diff_and_commit_round_trip() {
    let (dir, _) = setup();
    let run = |args: &[&str]| {
        Command::new("git")
            .arg("-C")
            .arg(dir.path())
            .args(args)
            .env("GIT_TERMINAL_PROMPT", "0")
            .output()
            .unwrap()
    };
    assert!(run(&["init", "-q"]).status.success());
    assert!(run(&["config", "user.email", "desktop@example.test"])
        .status
        .success());
    assert!(run(&["config", "user.name", "Desktop Test"])
        .status
        .success());
    assert!(run(&["add", "-A"]).status.success());
    assert!(run(&["commit", "-qm", "initial"]).status.success());

    let workspace = Workspace::open(dir.path()).unwrap();
    let info = workspace_info(&workspace);
    assert!(info.git.is_some());

    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    let status = git_status(&workspace).unwrap().unwrap();
    assert!(!status.clean);
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "readme.md" && file.status == "modified"));

    let diff = git_diff(&workspace, "readme.md", "head", None).unwrap();
    assert_eq!(diff.original, "# hello");
    assert_eq!(diff.modified, "# changed");

    // 提交只带走索引区：未暂存的修改必须被拒绝。
    assert!(matches!(
        git_commit(&workspace, "update readme"),
        Err(FsError::NothingToCommit)
    ));
    git_stage(&workspace, "readme.md").unwrap();
    let committed = git_commit(&workspace, "update readme").unwrap();
    assert!(committed.clean);
    assert!(git_diff(&workspace, "readme.md", "head", None)
        .unwrap_err()
        .to_string()
        .contains("no uncommitted changes"));
}

#[test]
fn worktree_create_list_and_remove_round_trip() {
    let parent = tempfile::tempdir().unwrap();
    let repo = parent.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(repo.join("readme.md"), "# hello").unwrap();
    init_repo(&repo);
    let workspace = Workspace::open(&repo).unwrap();

    let sibling = parent.path().join("repo-feature");
    let created =
        git_worktree_create(&workspace, sibling.to_string_lossy().as_ref(), "feature").unwrap();
    assert_eq!(created.len(), 2);
    // 主工作树身份来自 git 元数据，不依赖当前打开目录。
    assert!(created[0].is_main);
    assert!(created[0].is_current);
    assert!(!created[0].detached);
    assert!(created.iter().any(|worktree| {
        worktree.branch == "feature"
            && same_path(Path::new(&worktree.path), &sibling)
            && worktree.locked == false
            && !worktree.is_main
            && !worktree.is_current
            && !worktree.detached
            && worktree.managed
    }));

    // 从 linked worktree 观察时，当前工作树与主工作树仍是两个独立字段。
    let feature_workspace = Workspace::open(&sibling).unwrap();
    let from_feature = git_worktree_list(&feature_workspace).unwrap();
    let feature_row = from_feature.iter().find(|row| row.branch == "feature").unwrap();
    let main_row = from_feature.iter().find(|row| row.is_main).unwrap();
    assert!(feature_row.is_current);
    assert!(!feature_row.is_main);
    assert_eq!(main_row.branch, "main");
    assert!(!main_row.is_current);

    let planned = parent.path().join("repo-planned");
    let planned_rows = git_worktree_create_from_branch(
        &workspace,
        planned.to_string_lossy().as_ref(),
        "ipx/planned",
        "main",
    ).unwrap();
    let main_head = planned_rows.iter().find(|worktree| worktree.branch == "main").unwrap().head.clone();
    let child = planned_rows.iter().find(|worktree| worktree.branch == "ipx/planned").unwrap();
    assert_eq!(child.head, main_head);
    assert!(same_path(Path::new(&child.path), &planned));
    git_worktree_remove(&workspace, planned.to_string_lossy().as_ref(), false).unwrap();

    // 分支已存在时拒绝，不会覆盖已有分支。
    let other = parent.path().join("repo-other");
    assert!(git_worktree_create(&workspace, other.to_string_lossy().as_ref(), "feature").is_err());
    // 仓库内部与仓库父目录之外都拒绝。
    assert!(git_worktree_create(
        &workspace,
        repo.join("nested").to_string_lossy().as_ref(),
        "nested",
    )
    .is_err());
    let outside = std::env::temp_dir().join(format!("ipx-worktree-outside-{}", std::process::id()));
    assert!(
        git_worktree_create(&workspace, outside.to_string_lossy().as_ref(), "escape",).is_err()
    );
    assert!(git_worktree_create(&workspace, sibling.to_string_lossy().as_ref(), "-bad",).is_err());

    // 非强制移除会拒绝有未提交改动或已锁定的工作树。
    fs::write(sibling.join("dirty.txt"), "dirty").unwrap();
    let dirty = git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false)
        .unwrap_err()
        .to_string();
    assert!(dirty.contains("uncommitted changes"));
    fs::remove_file(sibling.join("dirty.txt")).unwrap();

    let lock = Command::new("git")
        .arg("-C")
        .arg(&repo)
        .args(["worktree", "lock", sibling.to_string_lossy().as_ref()])
        .output()
        .unwrap();
    assert!(lock.status.success());
    let locked = git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false)
        .unwrap_err()
        .to_string();
    assert!(locked.contains("locked"));
    let unlock = Command::new("git")
        .arg("-C")
        .arg(&repo)
        .args(["worktree", "unlock", sibling.to_string_lossy().as_ref()])
        .output()
        .unwrap();
    assert!(unlock.status.success());

    let remaining =
        git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false).unwrap();
    assert_eq!(remaining.len(), 1);
    // 主工作树不能删除。
    assert!(git_worktree_remove(
        &workspace,
        workspace.root().to_string_lossy().as_ref(),
        true,
    )
    .is_err());
}

#[test]
fn worktree_identity_and_branch_cleanup_protections() {
    let parent = tempfile::tempdir().unwrap();
    let repo = parent.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(repo.join("readme.md"), "# hello").unwrap();
    init_repo(&repo);
    let workspace = Workspace::open(&repo).unwrap();

    // detached HEAD 的工作树：不是主工作树，也不属于可清理分支。
    let detached_path = parent.path().join("repo-detached");
    let detached = Command::new("git")
        .arg("-C")
        .arg(&repo)
        .args([
            "worktree",
            "add",
            "--detach",
            detached_path.to_string_lossy().as_ref(),
        ])
        .output()
        .unwrap();
    assert!(detached.status.success());
    let rows = git_worktree_list(&workspace).unwrap();
    let detached_row = rows
        .iter()
        .find(|row| same_path(Path::new(&row.path), &detached_path))
        .unwrap();
    assert!(detached_row.detached);
    assert!(!detached_row.is_main);
    assert!(!detached_row.managed);

    // 已合并的 IPX 分支：目录移除后可以安全删除。
    let merged_path = parent.path().join("repo-merged");
    git_worktree_create(&workspace, merged_path.to_string_lossy().as_ref(), "ipx/merged").unwrap();
    git_worktree_remove(&workspace, merged_path.to_string_lossy().as_ref(), false).unwrap();
    let cleaned = git_branch_cleanup(&workspace, "ipx/merged").unwrap();
    assert!(cleaned.removed, "merged managed branch should be removed");
    assert!(!git_branches(&workspace)
        .unwrap()
        .iter()
        .any(|branch| branch.name == "ipx/merged"));

    // 未合并的 IPX 分支：保留并返回原因，不视为整体失败。
    let unmerged_path = parent.path().join("repo-unmerged");
    git_worktree_create(
        &workspace,
        unmerged_path.to_string_lossy().as_ref(),
        "ipx/unmerged",
    )
    .unwrap();
    fs::write(unmerged_path.join("new.txt"), "new").unwrap();
    for args in [vec!["add", "-A"], vec!["commit", "-qm", "work in progress"]] {
        let output = Command::new("git")
            .arg("-C")
            .arg(&unmerged_path)
            .args(&args)
            .output()
            .unwrap();
        assert!(output.status.success());
    }
    git_worktree_remove(&workspace, unmerged_path.to_string_lossy().as_ref(), false).unwrap();
    let kept = git_branch_cleanup(&workspace, "ipx/unmerged").unwrap();
    assert!(!kept.removed);
    assert!(kept.reason.is_some());
    assert!(git_branches(&workspace)
        .unwrap()
        .iter()
        .any(|branch| branch.name == "ipx/unmerged"));

    // 用户已有分支没有 IPX 标记，禁止推断所有权。
    let user_branch = Command::new("git")
        .arg("-C")
        .arg(&repo)
        .args(["branch", "user/branch"])
        .output()
        .unwrap();
    assert!(user_branch.status.success());
    let refused = git_branch_cleanup(&workspace, "user/branch")
        .unwrap_err()
        .to_string();
    assert!(refused.contains("not managed"), "unexpected: {refused}");

    // 仍被其他工作树检出的分支禁止删除。
    let busy_path = parent.path().join("repo-busy");
    git_worktree_create(&workspace, busy_path.to_string_lossy().as_ref(), "ipx/busy").unwrap();
    let busy = git_branch_cleanup(&workspace, "ipx/busy")
        .unwrap_err()
        .to_string();
    assert!(busy.contains("checked out"), "unexpected: {busy}");
}

#[test]
fn branch_cleanup_judges_merged_against_integration_branch() {
    let parent = tempfile::tempdir().unwrap();
    let repo = parent.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(repo.join("readme.md"), "# hello").unwrap();
    init_repo(&repo);
    let workspace = Workspace::open(&repo).unwrap();

    let git_in_repo = |args: &[&str]| {
        let output = Command::new("git")
            .arg("-C")
            .arg(&repo)
            .args(args)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "git {args:?} failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    };
    let git_in_worktree = |path: &std::path::Path, args: &[&str]| {
        let output = Command::new("git")
            .arg("-C")
            .arg(path)
            .args(args)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "git {args:?} failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    };

    // 先分出一个不包含后续合并的 other，模拟用户把主工作区停在功能分支上。
    git_in_repo(&["branch", "other"]);

    // 分支已合并进 main，但 HEAD 在 other：清理仍应成功，不能留下残留分支。
    let merged_path = parent.path().join("repo-merged");
    git_worktree_create(&workspace, merged_path.to_string_lossy().as_ref(), "ipx/merged").unwrap();
    git_in_worktree(&merged_path, &["commit", "-qm", "merged work", "--allow-empty"]);
    git_in_repo(&["merge", "-q", "--no-ff", "ipx/merged", "-m", "merge ipx/merged"]);
    git_in_repo(&["checkout", "-q", "other"]);
    git_worktree_remove(&workspace, merged_path.to_string_lossy().as_ref(), false).unwrap();
    let cleaned = git_branch_cleanup(&workspace, "ipx/merged").unwrap();
    assert!(
        cleaned.removed,
        "branch merged into main must be removable while HEAD is another branch: {:?}",
        cleaned.reason
    );

    // 分支只合并进当前 HEAD（feature）而未进入 main：必须保留，不能按 HEAD 误删。
    git_in_repo(&["checkout", "-q", "-b", "feature"]);
    let risky_path = parent.path().join("repo-risky");
    git_worktree_create(&workspace, risky_path.to_string_lossy().as_ref(), "ipx/risky").unwrap();
    git_in_worktree(&risky_path, &["commit", "-qm", "risky work", "--allow-empty"]);
    git_in_repo(&["merge", "-q", "--no-ff", "ipx/risky", "-m", "merge ipx/risky"]);
    git_worktree_remove(&workspace, risky_path.to_string_lossy().as_ref(), false).unwrap();
    let kept = git_branch_cleanup(&workspace, "ipx/risky").unwrap();
    assert!(!kept.removed, "branch not merged into main must be kept");
    assert!(kept.reason.as_deref().unwrap_or("").contains("not merged"));
    assert!(git_branches(&workspace)
        .unwrap()
        .iter()
        .any(|branch| branch.name == "ipx/risky"));
}

#[test]
fn branch_cleanup_keeps_branch_when_integration_branch_is_unknown() {
    let parent = tempfile::tempdir().unwrap();
    let repo = parent.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(repo.join("readme.md"), "# hello").unwrap();
    let run = |args: &[&str]| {
        let output = Command::new("git")
            .arg("-C")
            .arg(&repo)
            .args(args)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "git {args:?} failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    };
    for args in [
        vec!["init", "-q", "-b", "trunk"],
        vec!["config", "user.email", "desktop@example.test"],
        vec!["config", "user.name", "Desktop Test"],
        vec!["add", "-A"],
        vec!["commit", "-qm", "initial"],
    ] {
        run(&args);
    }
    let workspace = Workspace::open(&repo).unwrap();

    let path = parent.path().join("repo-trunk");
    git_worktree_create(&workspace, path.to_string_lossy().as_ref(), "ipx/trunk").unwrap();
    git_worktree_remove(&workspace, path.to_string_lossy().as_ref(), false).unwrap();
    let kept = git_branch_cleanup(&workspace, "ipx/trunk").unwrap();
    assert!(!kept.removed, "unknown integration branch must not delete anything");
    assert!(kept
        .reason
        .as_deref()
        .unwrap_or("")
        .contains("integration branch"));
}

#[test]
fn branch_cleanup_audit_records_removed_retained_and_refused() {
    let removed = branch_cleanup_audit_payload(
        "ipx/removed",
        &Ok(BranchCleanup {
            branch: "ipx/removed".to_string(),
            removed: true,
            reason: None,
        }),
    );
    assert_eq!(removed["branch"], "ipx/removed");
    assert_eq!(removed["removed"], true);

    let retained = branch_cleanup_audit_payload(
        "ipx/retained",
        &Ok(BranchCleanup {
            branch: "ipx/retained".to_string(),
            removed: false,
            reason: Some("branch ipx/retained is not merged into main".to_string()),
        }),
    );
    assert_eq!(retained["removed"], false);
    assert_eq!(
        retained["reason"],
        "branch ipx/retained is not merged into main"
    );

    let refused = branch_cleanup_audit_payload(
        "user/branch",
        &Err("branch user/branch is not managed by IPX".to_string()),
    );
    assert_eq!(refused["removed"], false);
    assert_eq!(refused["error"], "branch user/branch is not managed by IPX");
}

#[test]
fn checkpoint_create_list_and_restore_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    fs::write(dir.path().join("draft.md"), "draft").unwrap();
    let checkpoint = checkpoint_create(&workspace, "before the fix").unwrap();
    assert_eq!(checkpoint.message, "before the fix");
    assert!(checkpoint.commit.len() >= 7);

    // 索引恢复，但工作区内容原样保留（含未跟踪文件）。
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# changed"
    );
    assert!(dir.path().join("draft.md").exists());
    let status = git_status(&workspace).unwrap().unwrap();
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "readme.md" && file.status == "modified"));
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "draft.md" && file.status == "untracked"));

    let listed = checkpoint_list(&workspace).unwrap();
    assert_eq!(listed.len(), 1);
    assert_eq!(listed[0].id, checkpoint.id);
    assert_eq!(listed[0].message, "before the fix");

    // 破坏已跟踪文件后恢复；未跟踪文件保留。
    fs::write(dir.path().join("readme.md"), "# broken").unwrap();
    fs::remove_file(dir.path().join("readme.md")).unwrap();
    checkpoint_restore(&workspace, &checkpoint.id).unwrap();
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# changed"
    );
    assert!(dir.path().join("draft.md").exists());
    assert!(checkpoint_restore(&workspace, "zzzzzz").is_err());
}

#[test]
fn stages_and_unstages_files_and_all() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    fs::write(dir.path().join("draft.md"), "draft").unwrap();
    let status = git_stage(&workspace, "readme.md").unwrap();
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "readme.md" && file.staged && file.index == "M"));
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "draft.md" && file.untracked && !file.staged));

    let status = git_unstage(&workspace, "readme.md").unwrap();
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "readme.md" && !file.staged && file.unstaged));
    assert!(git_unstage(&workspace, "readme.md").is_err());

    let status = git_stage_all(&workspace).unwrap();
    assert!(status.files.iter().all(|file| file.staged));
    let status = git_unstage_all(&workspace).unwrap();
    assert!(status.files.iter().all(|file| !file.staged));
    assert!(status
        .files
        .iter()
        .any(|file| file.path == "draft.md" && file.untracked));
}

#[test]
fn diff_modes_separate_index_and_worktree() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::write(dir.path().join("readme.md"), "# staged").unwrap();
    git_stage(&workspace, "readme.md").unwrap();
    fs::write(dir.path().join("readme.md"), "# worktree").unwrap();

    let head = git_diff(&workspace, "readme.md", "head", None).unwrap();
    assert_eq!(head.original, "# hello");
    assert_eq!(head.modified, "# worktree");

    let staged = git_diff(&workspace, "readme.md", "staged", None).unwrap();
    assert_eq!(staged.original, "# hello");
    assert_eq!(staged.modified, "# staged");

    let worktree = git_diff(&workspace, "readme.md", "worktree", None).unwrap();
    assert_eq!(worktree.original, "# staged");
    assert_eq!(worktree.modified, "# worktree");
    assert!(git_diff(&workspace, "readme.md", "unknown", None).is_err());
}

#[test]
fn branch_create_and_delete_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    let branches = git_branch_create(&workspace, "feature", true).unwrap();
    assert!(branches
        .iter()
        .any(|branch| branch.name == "feature" && branch.current));
    assert!(git_branch_create(&workspace, "feature", false).is_err());
    assert!(git_branch_create(&workspace, "-bad", false).is_err());
    assert!(git_branch_delete(&workspace, "feature", false).is_err());

    git_checkout(&workspace, "main").unwrap();
    let branches = git_branch_delete(&workspace, "feature", false).unwrap();
    assert!(branches.iter().all(|branch| branch.name != "feature"));
}

#[test]
fn commit_history_detail_and_diff_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    fs::write(dir.path().join("notes.md"), "new file").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "second commit").unwrap();

    let log = git_log(&workspace, 10).unwrap();
    assert_eq!(log.len(), 2);
    assert_eq!(log[0].subject, "second commit");
    assert_eq!(log[1].subject, "initial");

    let detail = git_commit_detail(&workspace, &log[0].hash).unwrap();
    assert_eq!(detail.commit.subject, "second commit");
    assert!(detail
        .files
        .iter()
        .any(|file| file.path == "readme.md" && file.status == "modified" && file.added > 0));
    assert!(detail
        .files
        .iter()
        .any(|file| file.path == "notes.md" && file.status == "added"));

    let diff = git_commit_diff(&workspace, &log[0].hash, "readme.md").unwrap();
    assert_eq!(diff.original, "# hello");
    assert_eq!(diff.modified, "# changed");

    // 根提交没有父版本，原内容为空。
    let root = git_commit_detail(&workspace, &log[1].hash).unwrap();
    assert!(root.files.iter().any(|file| file.path == "readme.md"));
    let root_diff = git_commit_diff(&workspace, &log[1].hash, "readme.md").unwrap();
    assert!(root_diff.original.is_empty());
    assert_eq!(root_diff.modified, "# hello");
    assert!(git_commit_detail(&workspace, "zzzz").is_err());
}

#[test]
fn commit_detail_handles_rename_delete_and_binary() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("old-name.txt"), "same text\n").unwrap();
    fs::write(dir.path().join("removed.txt"), "remove me\n").unwrap();
    fs::write(dir.path().join("asset.bin"), b"old\0binary").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::rename(
        dir.path().join("old-name.txt"),
        dir.path().join("new-name.txt"),
    )
    .unwrap();
    fs::remove_file(dir.path().join("removed.txt")).unwrap();
    fs::write(dir.path().join("asset.bin"), b"new\0binary payload").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "rename delete binary").unwrap();
    let commit = git_log(&workspace, 1).unwrap().remove(0);
    let detail = git_commit_detail(&workspace, &commit.hash).unwrap();

    let renamed = detail
        .files
        .iter()
        .find(|file| file.path == "new-name.txt")
        .unwrap();
    assert_eq!(renamed.from.as_deref(), Some("old-name.txt"));
    assert_eq!(renamed.status, "renamed");
    let renamed_diff = git_commit_diff(&workspace, &commit.hash, "new-name.txt").unwrap();
    assert_eq!(renamed_diff.original, "same text\n");
    assert_eq!(renamed_diff.modified, "same text\n");

    let deleted = detail
        .files
        .iter()
        .find(|file| file.path == "removed.txt")
        .unwrap();
    assert_eq!(deleted.status, "deleted");
    let deleted_diff = git_commit_diff(&workspace, &commit.hash, "removed.txt").unwrap();
    assert_eq!(deleted_diff.original, "remove me\n");
    assert!(deleted_diff.modified.is_empty());
    assert_eq!(deleted_diff.modified_size, None);

    let binary = detail
        .files
        .iter()
        .find(|file| file.path == "asset.bin")
        .unwrap();
    assert!(binary.binary);
    let binary_diff = git_commit_diff(&workspace, &commit.hash, "asset.bin").unwrap();
    assert!(binary_diff.binary);
    assert!(binary_diff.original_size.is_some() || binary_diff.modified_size.is_some());
}

#[test]
fn merge_conflicts_can_be_resolved_or_aborted() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    git_branch_create(&workspace, "feature", true).unwrap();
    fs::write(dir.path().join("readme.md"), "# feature").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "feature side").unwrap();
    git_checkout(&workspace, "main").unwrap();
    fs::write(dir.path().join("readme.md"), "# main").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "main side").unwrap();

    let status = git_merge(&workspace, "feature").unwrap();
    assert!(status.merging);
    assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
    assert!(matches!(
        git_commit(&workspace, "merge"),
        Err(FsError::Git(_))
    ));

    let status = git_resolve_conflict(&workspace, "readme.md", "ours").unwrap();
    assert!(status.conflicts.is_empty());
    // ours 版本与当前 HEAD 相同，索引区没有差异，但合并仍可收尾提交。
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# main"
    );
    git_commit(&workspace, "merge feature").unwrap();
    let log = git_log(&workspace, 1).unwrap();
    let detail = git_commit_detail(&workspace, &log[0].hash).unwrap();
    assert_eq!(detail.commit.subject, "merge feature");
}

#[test]
fn merge_can_be_aborted() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    git_branch_create(&workspace, "feature", true).unwrap();
    fs::write(dir.path().join("readme.md"), "# feature").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "feature side").unwrap();
    git_checkout(&workspace, "main").unwrap();
    fs::write(dir.path().join("readme.md"), "# main").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "main side").unwrap();

    let status = git_merge(&workspace, "feature").unwrap();
    assert!(status.merging);
    assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
    let status = git_merge_abort(&workspace).unwrap();
    assert!(status.conflicts.is_empty());
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# main"
    );
}

#[test]
fn reset_hard_moves_back_to_a_commit() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();
    let first = git_log(&workspace, 1).unwrap()[0].hash.clone();

    fs::write(dir.path().join("readme.md"), "# changed").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "second").unwrap();

    let status = git_reset(&workspace, &first).unwrap();
    assert!(status.clean);
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# hello"
    );
    assert!(git_reset(&workspace, "zzzz").is_err());
}

#[test]
fn commit_graph_tags_and_file_history_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "line one\n").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    let first = git_log(&workspace, 1).unwrap()[0].hash.clone();
    assert!(git_log(&workspace, 1).unwrap()[0].parents.is_empty());

    fs::write(dir.path().join("readme.md"), "line one\nline two\n").unwrap();
    fs::create_dir_all(dir.path().join("docs")).unwrap();
    fs::write(dir.path().join("docs/other.md"), "other\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "second").unwrap();
    let second = git_log(&workspace, 1).unwrap()[0].hash.clone();

    let log = git_log(&workspace, 10).unwrap();
    assert_eq!(log.len(), 2);
    assert_eq!(log[0].hash, second);
    assert_eq!(log[0].parents, vec![first.clone()]);

    // Tag：轻量 + 附注，重复与非法名称都拒绝。
    assert!(git_tags(&workspace).unwrap().is_empty());
    let tags = git_tag_create(&workspace, "v1", "", None).unwrap();
    assert_eq!(tags.len(), 1);
    assert_eq!(tags[0].name, "v1");
    assert_eq!(tags[0].target.len(), 7);
    let tags = git_tag_create(&workspace, "v2", "release two", Some(&second)).unwrap();
    assert!(tags
        .iter()
        .any(|tag| tag.name == "v2" && tag.subject == "release two"));
    assert!(git_tag_create(&workspace, "v1", "", None).is_err());
    assert!(git_tag_create(&workspace, "-bad", "", None).is_err());
    assert!(git_tag_create(&workspace, "bad name", "", None).is_err());
    let tags = git_tag_delete(&workspace, "v1").unwrap();
    assert!(tags.iter().all(|tag| tag.name != "v1"));
    assert!(git_tag_delete(&workspace, "missing").is_err());

    // 单文件历史只包含触碰该文件的提交；未跟踪文件没有历史。
    let history = git_file_history(&workspace, "readme.md", 20).unwrap();
    assert_eq!(history.len(), 2);
    let other = git_file_history(&workspace, "docs/other.md", 20).unwrap();
    assert_eq!(other.len(), 1);
    assert_eq!(other[0].subject, "second");
    assert!(git_file_history(&workspace, "missing.md", 20)
        .unwrap()
        .is_empty());
}

#[test]
fn git_blame_and_rebase_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "line one\nline two\n").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();
    let first = git_log(&workspace, 1).unwrap()[0].hash.clone();

    fs::write(dir.path().join("readme.md"), "line one\nline two changed\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "second").unwrap();
    let second = git_log(&workspace, 1).unwrap()[0].hash.clone();

    let blame = git_blame(&workspace, "readme.md").unwrap();
    assert!(!blame.truncated);
    assert_eq!(blame.lines.len(), 2);
    assert_eq!(blame.lines[0].line, 1);
    assert_eq!(blame.lines[0].hash, first);
    assert_eq!(blame.lines[1].hash, second);
    assert_eq!(blame.lines[1].content, "line two changed");
    assert_eq!(blame.lines[0].author, "Desktop Test");
    assert!(blame.lines.iter().all(|line| line.time > 0));
    assert!(git_blame(&workspace, "missing.md").is_err());

    // feature 落后于 main 时变基：历史重排且工作区干净。
    git_branch_create(&workspace, "feature", true).unwrap();
    fs::write(dir.path().join("feature.md"), "feature\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "feature work").unwrap();
    git_checkout(&workspace, "main").unwrap();
    fs::write(dir.path().join("main.md"), "main\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "main work").unwrap();
    git_checkout(&workspace, "feature").unwrap();

    let status = git_rebase(&workspace, "main").unwrap();
    assert!(!status.rebasing);
    assert!(status.clean);
    let log = git_log(&workspace, 10).unwrap();
    assert_eq!(log[0].subject, "feature work");
    assert_eq!(log[1].subject, "main work");

    assert!(git_rebase(&workspace, "feature").is_err());
    assert!(git_rebase(&workspace, "-x").is_err());
    assert!(git_rebase_continue(&workspace).is_err());
}

#[test]
fn rebase_conflicts_can_be_aborted_or_continued() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    git_branch_create(&workspace, "feature", true).unwrap();
    fs::write(dir.path().join("readme.md"), "# feature\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "feature side").unwrap();
    git_checkout(&workspace, "main").unwrap();
    fs::write(dir.path().join("readme.md"), "# main\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "main side").unwrap();
    git_checkout(&workspace, "feature").unwrap();

    let status = git_rebase(&workspace, "main").unwrap();
    assert!(status.rebasing);
    assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
    let status = git_rebase_abort(&workspace).unwrap();
    assert!(!status.rebasing);
    assert!(status.conflicts.is_empty());
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# feature\n"
    );

    // 解决冲突后继续，rebase 收尾。
    let status = git_rebase(&workspace, "main").unwrap();
    assert!(status.rebasing);
    git_resolve_conflict(&workspace, "readme.md", "theirs").unwrap();
    let status = git_rebase_continue(&workspace).unwrap();
    assert!(!status.rebasing);
    assert!(status.clean);
    assert_eq!(
        fs::read_to_string(dir.path().join("readme.md")).unwrap(),
        "# feature\n"
    );
}

#[test]
fn commit_suggestion_follows_conventional_commits() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
    fs::create_dir_all(dir.path().join("docs")).unwrap();
    fs::write(dir.path().join("docs/guide.md"), "guide\n").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    fs::write(dir.path().join("readme.md"), "# changed\n").unwrap();
    fs::write(dir.path().join("docs/guide.md"), "guide changed\n").unwrap();
    git_stage_all(&workspace).unwrap();
    let suggestion = git_suggest_commit(&workspace).unwrap();
    assert_eq!(suggestion.staged, 2);
    assert_eq!(suggestion.message, "docs: 更新 2 个文件");

    git_commit(&workspace, &suggestion.message).unwrap();
    fs::create_dir_all(dir.path().join("src")).unwrap();
    fs::write(dir.path().join("src/lib.rs"), "pub fn a() {}\n").unwrap();
    git_stage_all(&workspace).unwrap();
    let suggestion = git_suggest_commit(&workspace).unwrap();
    assert_eq!(suggestion.message, "feat(src): 更新 lib.rs");
    git_commit(&workspace, &suggestion.message).unwrap();

    fs::remove_file(dir.path().join("src/lib.rs")).unwrap();
    git_stage_all(&workspace).unwrap();
    let suggestion = git_suggest_commit(&workspace).unwrap();
    assert_eq!(suggestion.message, "refactor(src): 删除 lib.rs");
    git_commit(&workspace, "cleanup").unwrap();
    assert!(matches!(
        git_suggest_commit(&workspace),
        Err(FsError::NothingToCommit)
    ));
}

#[test]
fn remote_management_and_pr_preview() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
    init_repo(dir.path());
    let workspace = Workspace::open(dir.path()).unwrap();

    assert_eq!(
        parse_remote_url("git@github.com:acme/demo.git"),
        Some(("github.com".to_string(), "acme/demo".to_string()))
    );
    assert_eq!(
        parse_remote_url("ssh://git@gitlab.com/group/sub/repo.git"),
        Some(("gitlab.com".to_string(), "group/sub/repo".to_string()))
    );
    assert_eq!(
        parse_remote_url("https://github.com/acme/demo"),
        Some(("github.com".to_string(), "acme/demo".to_string()))
    );
    assert!(git_remote_add(&workspace, "origin", "file:///tmp/repo").is_err());
    assert!(git_remote_add(&workspace, "bad name", "https://github.com/a/b.git").is_err());
    // 无远端时无法生成 PR 预检。
    assert!(git_pr_preview(&workspace, None).is_err());

    let remotes = git_remote_add(&workspace, "origin", "https://github.com/acme/demo.git").unwrap();
    assert_eq!(remotes.len(), 1);
    assert!(git_remote_add(&workspace, "origin", "https://github.com/acme/other.git").is_err());
    let remotes = git_remote_add(&workspace, "backup", "git@github.com:acme/demo.git").unwrap();
    assert_eq!(remotes.len(), 2);
    let remotes = git_remote_remove(&workspace, "backup").unwrap();
    assert_eq!(remotes.len(), 1);
    assert!(git_remote_remove(&workspace, "backup").is_err());

    git_branch_create(&workspace, "feature", true).unwrap();
    fs::write(dir.path().join("feature.md"), "feature\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "feature work").unwrap();
    git_checkout(&workspace, "main").unwrap();
    fs::write(dir.path().join("main.md"), "main\n").unwrap();
    git_stage_all(&workspace).unwrap();
    git_commit(&workspace, "main work").unwrap();
    git_checkout(&workspace, "feature").unwrap();

    let preview = git_pr_preview(&workspace, Some("main")).unwrap();
    assert_eq!(preview.provider, "github");
    assert_eq!(preview.remote, "origin");
    assert_eq!(preview.base, "main");
    assert_eq!(preview.head, "feature");
    assert_eq!(preview.ahead.len(), 1);
    assert_eq!(preview.ahead[0].subject, "feature work");
    assert_eq!(preview.behind, 1);
    assert!(!preview.pushed);
    let url = preview.url.unwrap();
    assert!(
        url.contains("github.com/acme/demo/compare/main...feature"),
        "{url}"
    );

    assert!(git_pr_preview(&workspace, Some("missing")).is_err());
    let preview = git_pr_preview(&workspace, None).unwrap();
    assert_eq!(preview.base, "main");
}

#[test]
fn external_link_only_accepts_web_urls() {
    assert!(checked_external_url("https://github.com/acme/demo/pull/1").is_ok());
    assert!(checked_external_url(" http://example.com/compare ").is_ok());
    assert!(checked_external_url("file:///etc/passwd").is_err());
    assert!(checked_external_url("javascript:alert(1)").is_err());
    assert!(checked_external_url("-https://example.com").is_err());
}
