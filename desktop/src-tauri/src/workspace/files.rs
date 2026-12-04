use super::*;

pub(crate) fn io_error(path: &Path, source: std::io::Error) -> FsError {
    FsError::Io {
        path: path.display().to_string(),
        source,
    }
}

pub(crate) fn relative(requested: &str) -> Result<PathBuf, FsError> {
    let requested = requested.trim();
    if requested.contains('\0') {
        return Err(FsError::NotRelative(requested.to_string()));
    }
    let path = Path::new(requested);
    if path.is_absolute() {
        return Err(FsError::NotRelative(requested.to_string()));
    }
    for component in path.components() {
        match component {
            Component::Normal(_) | Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(FsError::NotRelative(requested.to_string()));
            }
        }
    }
    Ok(path.to_path_buf())
}

/// 解析要写入或新建的路径。已存在的目标仍要走 `Workspace::resolve`，
/// 这样符号链接逃逸不会被写入动作绕过；新目标只信任已解析的父目录。
pub(crate) fn resolve_for_write(
    workspace: &Workspace,
    requested: &str,
) -> Result<PathBuf, FsError> {
    let relative = relative(requested)?;
    let file_name = relative
        .file_name()
        .ok_or_else(|| FsError::NotRelative(requested.to_string()))?;
    let parent_rel = relative.parent().unwrap_or_else(|| Path::new(""));
    let parent_raw = parent_rel
        .components()
        .map(|component| component.as_os_str().to_string_lossy().to_string())
        .collect::<Vec<_>>()
        .join("/");
    let parent = workspace.resolve(&parent_raw)?;
    if !parent.is_dir() {
        return Err(FsError::NotADirectory(parent_raw));
    }

    let candidate = parent.join(file_name);
    match fs::symlink_metadata(&candidate) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() {
                // 悬空链接也能在这里被拦住：它的目标可能在工作区外。
                let real = candidate
                    .canonicalize()
                    .map_err(|_| FsError::NotRelative(requested.to_string()))?;
                if !real.starts_with(workspace.root()) {
                    return Err(FsError::Workspace(WorkspaceError::Outside(
                        requested.to_string(),
                    )));
                }
                return Ok(real);
            }
            Ok(candidate)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(candidate),
        Err(error) => Err(io_error(&candidate, error)),
    }
}

pub fn workspace_info(workspace: &Workspace) -> WorkspaceInfo {
    WorkspaceInfo {
        root: workspace.root().display().to_string(),
        name: workspace
            .root()
            .file_name()
            .map(|name| name.to_string_lossy().to_string())
            .unwrap_or_else(|| workspace.root().display().to_string()),
        git: git_info(workspace),
    }
}

pub fn list_entries(workspace: &Workspace, path: &str) -> Result<Vec<Entry>, FsError> {
    let directory = workspace.resolve(path)?;
    if !directory.is_dir() {
        return Err(FsError::NotADirectory(path.to_string()));
    }
    let mut entries = Vec::new();
    for item in fs::read_dir(&directory).map_err(|error| io_error(&directory, error))? {
        let Ok(item) = item else { continue };
        let name = item.file_name().to_string_lossy().to_string();
        if name == ".git" || name == ".DS_Store" {
            continue;
        }
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        let kind = if file_type.is_file() {
            "file"
        } else if file_type.is_dir() {
            "dir"
        } else if file_type.is_symlink() {
            "symlink"
        } else {
            "other"
        };
        let size = if file_type.is_file() {
            item.metadata().ok().map(|metadata| metadata.len())
        } else {
            None
        };
        entries.push(Entry {
            name: name.clone(),
            path: join_requested(path, &name),
            kind: kind.to_string(),
            size,
        });
    }
    entries.sort_by(|left, right| {
        let left_dir = left.kind == "dir";
        let right_dir = right.kind == "dir";
        right_dir
            .cmp(&left_dir)
            .then_with(|| left.name.to_lowercase().cmp(&right.name.to_lowercase()))
    });
    Ok(entries)
}

pub(crate) fn join_requested(parent: &str, name: &str) -> String {
    if parent.trim().is_empty() {
        name.to_string()
    } else {
        format!("{}/{}", parent.trim_end_matches('/'), name)
    }
}

pub fn read_file(workspace: &Workspace, path: &str) -> Result<FileContent, FsError> {
    let file = workspace.resolve(path)?;
    let metadata = fs::metadata(&file).map_err(|error| io_error(&file, error))?;
    if !metadata.is_file() {
        return Err(FsError::IsDirectory(path.to_string()));
    }
    if metadata.len() > MAX_READ_BYTES {
        return Err(FsError::TooLarge {
            path: path.to_string(),
            size: metadata.len(),
            limit: MAX_READ_BYTES,
        });
    }
    let bytes = fs::read(&file).map_err(|error| io_error(&file, error))?;
    let binary = bytes.contains(&0) || std::str::from_utf8(&bytes).is_err();
    Ok(FileContent {
        path: workspace.display_path(&file),
        bytes: bytes.len() as u64,
        content: if binary {
            None
        } else {
            Some(String::from_utf8_lossy(&bytes).to_string())
        },
        preview: if binary {
            image_preview(path, &bytes)
        } else {
            None
        },
        binary,
    })
}

pub fn write_file(workspace: &Workspace, path: &str, content: &str) -> Result<(), FsError> {
    if content.len() > MAX_WRITE_BYTES {
        return Err(FsError::TooLarge {
            path: path.to_string(),
            size: content.len() as u64,
            limit: MAX_WRITE_BYTES as u64,
        });
    }
    let target = resolve_for_write(workspace, path)?;
    if let Ok(metadata) = fs::symlink_metadata(&target) {
        if metadata.is_dir() {
            return Err(FsError::IsDirectory(path.to_string()));
        }
        if !metadata.is_file() {
            return Err(FsError::NotAFile(path.to_string()));
        }
    }
    fs::write(&target, content.as_bytes()).map_err(|error| io_error(&target, error))
}

pub fn create_path(workspace: &Workspace, path: &str, kind: &str) -> Result<(), FsError> {
    if kind != "file" && kind != "dir" {
        return Err(FsError::InvalidKind(kind.to_string()));
    }
    let target = resolve_for_write(workspace, path)?;
    if fs::symlink_metadata(&target).is_ok() {
        return Err(FsError::AlreadyExists(path.to_string()));
    }
    if kind == "dir" {
        fs::create_dir(&target).map_err(|error| io_error(&target, error))
    } else {
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&target)
            .map_err(|error| io_error(&target, error))
            .map(|_| ())
    }
}

pub fn rename_path(workspace: &Workspace, from: &str, to: &str) -> Result<(), FsError> {
    if from.trim().is_empty() {
        return Err(FsError::IsRoot(from.to_string()));
    }
    let source = workspace.resolve(from)?;
    if source == workspace.root() {
        return Err(FsError::IsRoot(from.to_string()));
    }
    if fs::symlink_metadata(&source).is_err() {
        return Err(FsError::Io {
            path: from.to_string(),
            source: std::io::Error::from(std::io::ErrorKind::NotFound),
        });
    }
    let target = resolve_for_write(workspace, to)?;
    if fs::symlink_metadata(&target).is_ok() {
        return Err(FsError::AlreadyExists(to.to_string()));
    }
    fs::rename(&source, &target).map_err(|error| io_error(&source, error))
}

pub fn delete_path(workspace: &Workspace, path: &str) -> Result<(), FsError> {
    if path.trim().is_empty() {
        return Err(FsError::IsRoot(path.to_string()));
    }
    let target = workspace.resolve(path)?;
    if target == workspace.root() {
        return Err(FsError::IsRoot(path.to_string()));
    }
    let metadata = fs::symlink_metadata(&target).map_err(|error| io_error(&target, error))?;
    if metadata.is_dir() {
        fs::remove_dir_all(&target).map_err(|error| io_error(&target, error))
    } else {
        fs::remove_file(&target).map_err(|error| io_error(&target, error))
    }
}

pub fn search(workspace: &Workspace, query: &str) -> Vec<SearchHit> {
    let needle = query.trim().to_lowercase();
    if needle.is_empty() {
        return Vec::new();
    }
    let mut hits = Vec::new();
    walk_search(workspace, workspace.root(), &needle, 0, &mut hits);
    hits
}

pub(crate) fn walk_search(
    workspace: &Workspace,
    directory: &Path,
    needle: &str,
    depth: usize,
    hits: &mut Vec<SearchHit>,
) {
    if depth > 12 || hits.len() >= MAX_SEARCH_RESULTS {
        return;
    }
    let Ok(reader) = fs::read_dir(directory) else {
        return;
    };
    let mut items = reader.filter_map(Result::ok).collect::<Vec<_>>();
    items.sort_by_key(|item| item.file_name());
    for item in items {
        if hits.len() >= MAX_SEARCH_RESULTS {
            return;
        }
        let name = item.file_name().to_string_lossy().to_string();
        if name == ".DS_Store" {
            continue;
        }
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        let relative = workspace.display_path(&item.path());
        if file_type.is_dir() {
            if SKIP_DIRS.contains(&name.as_str()) {
                continue;
            }
            if relative.to_lowercase().contains(needle) || name.to_lowercase().contains(needle) {
                hits.push(SearchHit {
                    path: relative.clone(),
                    name: name.clone(),
                    kind: "dir".to_string(),
                });
            }
            walk_search(workspace, &item.path(), needle, depth + 1, hits);
        } else if name.to_lowercase().contains(needle) || relative.to_lowercase().contains(needle) {
            let kind = if file_type.is_symlink() {
                "symlink"
            } else if file_type.is_file() {
                "file"
            } else {
                "other"
            };
            hits.push(SearchHit {
                path: relative,
                name,
                kind: kind.to_string(),
            });
        }
    }
}

pub(crate) fn checked_external_url(url: &str) -> Result<String, FsError> {
    let url = url.trim();
    if url.is_empty() || url.len() > 2000 || url.contains('\0') || url.starts_with('-') {
        return Err(FsError::Git("link is invalid".to_string()));
    }
    let lowered = url.to_ascii_lowercase();
    if !lowered.starts_with("https://") && !lowered.starts_with("http://") {
        return Err(FsError::Git(
            "only http(s) links can be opened externally".to_string(),
        ));
    }
    Ok(url.to_string())
}

/// 用系统默认浏览器打开链接；只接受 http(s)，不使用 shell 拼接。
pub fn open_external(url: &str) -> Result<(), FsError> {
    let url = checked_external_url(url)?;
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        command.arg(&url);
        command
    };
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("cmd");
        command.args(["/C", "start", "", &url]);
        command
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut command = {
        let mut command = Command::new("xdg-open");
        command.arg(&url);
        command
    };
    command
        .spawn()
        .map_err(|error| FsError::OpenLink(error.to_string()))?;
    Ok(())
}

#[tauri::command]
pub async fn workspace_list(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<Vec<Entry>, String> {
    let workspace = current(&state).await?;
    blocking(move || list_entries(&workspace, &path)).await
}

#[tauri::command]
pub async fn workspace_read(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<FileContent, String> {
    let workspace = current(&state).await?;
    blocking(move || read_file(&workspace, &path)).await
}

#[tauri::command]
pub async fn workspace_write(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    content: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let bytes = content.len();
    blocking(move || write_file(&workspace, &path, &content)).await?;
    audit(
        &app,
        "workspace.write",
        json!({ "path": audit_path, "bytes": bytes }),
    );
    Ok(())
}

#[tauri::command]
pub async fn workspace_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    kind: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let audit_kind = kind.clone();
    blocking(move || create_path(&workspace, &path, &kind)).await?;
    audit(
        &app,
        "workspace.create",
        json!({ "path": audit_path, "kind": audit_kind }),
    );
    Ok(())
}

#[tauri::command]
pub async fn workspace_rename(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    from: String,
    to: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_to = to.clone();
    let audit_from = from.clone();
    blocking(move || rename_path(&workspace, &from, &to)).await?;
    audit(
        &app,
        "workspace.rename",
        json!({ "from": audit_from, "to": audit_to }),
    );
    Ok(())
}

#[tauri::command]
pub async fn workspace_delete(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    blocking(move || delete_path(&workspace, &path)).await?;
    audit(&app, "workspace.delete", json!({ "path": audit_path }));
    Ok(())
}

/// 把用户选择的本地文件（或剪贴板字节）复制进工作区附件目录，并准备好模型可读内容。
#[tauri::command]
pub async fn workspace_import_attachment(
    state: State<'_, WorkspaceState>,
    source_path: Option<String>,
    file_name: Option<String>,
    data_base64: Option<String>,
) -> Result<ChatAttachmentImport, String> {
    let workspace = current(&state).await?;
    blocking_message(move || -> Result<ChatAttachmentImport, String> {
        let (name, payload) = if let Some(source) = source_path {
            let path = PathBuf::from(&source);
            let name = file_name.unwrap_or_else(|| {
                path.file_name()
                    .map(|value| value.to_string_lossy().to_string())
                    .unwrap_or_else(|| "附件".to_string())
            });
            let payload = fs::read(&path)
                .map_err(|error| format!("读取附件失败：{}（{error}）", path.display()))?;
            (name, payload)
        } else if let Some(data) = data_base64 {
            let payload = BASE64
                .decode(data)
                .map_err(|error| format!("附件数据无效：{error}"))?;
            (
                file_name.unwrap_or_else(|| "粘贴的附件".to_string()),
                payload,
            )
        } else {
            return Err("没有提供附件来源".to_string());
        };
        import_chat_attachment(&workspace, &name, payload)
    })
    .await
}

pub(crate) fn import_chat_attachment(
    workspace: &Workspace,
    raw_name: &str,
    payload: Vec<u8>,
) -> Result<ChatAttachmentImport, String> {
    if payload.is_empty() {
        return Err("附件内容为空".to_string());
    }
    if payload.len() > MAX_ATTACHMENT_BYTES {
        return Err(format!(
            "附件超过 {} MB 限制",
            MAX_ATTACHMENT_BYTES / (1024 * 1024)
        ));
    }
    let name = sanitize_attachment_name(raw_name);
    let (kind, media_type) = attachment_type(&name);
    let ipx_dir = workspace.root().join(".ipx");
    fs::create_dir_all(&ipx_dir).map_err(|error| format!("创建附件目录失败：{error}"))?;
    // 附件属于本地临时数据，不应污染工作区 Git 状态。
    let ignore = ipx_dir.join(".gitignore");
    if !ignore.exists() {
        let _ = fs::write(&ignore, "*\n!.gitignore\n");
    }
    let uploads = ipx_dir.join("chat-uploads");
    fs::create_dir_all(&uploads).map_err(|error| format!("创建附件目录失败：{error}"))?;
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_millis())
        .unwrap_or_default();
    let unique = rand::random::<u16>();
    let stored_name = format!("{stamp}-{unique:04x}-{name}");
    let destination = uploads.join(&stored_name);
    fs::write(&destination, &payload).map_err(|error| format!("保存附件失败：{error}"))?;

    let mut text = None;
    let mut truncated = false;
    let mut ocr_error = None;
    if kind == "image" {
        match ocr_image(&destination) {
            Ok(recognized) => {
                let trimmed = recognized.trim().to_string();
                if !trimmed.is_empty() {
                    let (content, cut) = truncate_chars(&trimmed, MAX_ATTACHMENT_TEXT_CHARS);
                    text = Some(content);
                    truncated = cut;
                }
            }
            Err(error) => ocr_error = Some(error),
        }
    } else {
        match String::from_utf8(payload.clone()) {
            Ok(content) if !content.contains('\0') => {
                let (content, cut) = truncate_chars(&content, MAX_ATTACHMENT_TEXT_CHARS);
                text = Some(content);
                truncated = cut;
            }
            _ => {
                return Err(format!(
                    "「{name}」不是 UTF-8 文本，也不是支持的图片格式（PNG/JPG/WebP/GIF/HEIC 等）"
                ));
            }
        }
    }

    let preview = if kind == "image"
        && payload.len() <= MAX_ATTACHMENT_PREVIEW_BYTES
        && matches!(
            media_type,
            "image/png" | "image/jpeg" | "image/webp" | "image/gif"
        ) {
        Some(format!(
            "data:{media_type};base64,{}",
            BASE64.encode(&payload)
        ))
    } else {
        None
    };

    Ok(ChatAttachmentImport {
        name,
        path: format!(".ipx/chat-uploads/{stored_name}"),
        size: payload.len() as u64,
        kind: kind.to_string(),
        media_type: media_type.to_string(),
        text,
        truncated,
        preview,
        ocr_error,
    })
}

pub(crate) fn sanitize_attachment_name(raw: &str) -> String {
    let base = raw
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(raw)
        .trim()
        .trim_start_matches('.');
    let cleaned: String = base
        .chars()
        .map(|value| {
            if value.is_control() || matches!(value, '<' | '>' | ':' | '"' | '|' | '?' | '*') {
                '_'
            } else {
                value
            }
        })
        .take(80)
        .collect();
    if cleaned.is_empty() {
        "附件".to_string()
    } else {
        cleaned
    }
}

pub(crate) fn attachment_type(name: &str) -> (&'static str, &'static str) {
    let extension = name.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
    match extension.as_str() {
        "png" => ("image", "image/png"),
        "jpg" | "jpeg" => ("image", "image/jpeg"),
        "webp" => ("image", "image/webp"),
        "gif" => ("image", "image/gif"),
        "bmp" => ("image", "image/bmp"),
        "tif" | "tiff" => ("image", "image/tiff"),
        "heic" | "heif" => ("image", "image/heic"),
        "avif" => ("image", "image/avif"),
        "ico" => ("image", "image/x-icon"),
        _ => ("text", "text/plain"),
    }
}

pub(crate) fn truncate_chars(text: &str, limit: usize) -> (String, bool) {
    if text.chars().count() <= limit {
        (text.to_string(), false)
    } else {
        (text.chars().take(limit).collect(), true)
    }
}

/// 使用 macOS Vision 做本地 OCR：文本只在本机提取，不依赖外部服务。
#[cfg(target_os = "macos")]
pub(crate) fn ocr_image(path: &Path) -> Result<String, String> {
    use objc2::rc::autoreleasepool;
    use objc2::runtime::AnyObject;
    use objc2::AllocAnyThread;
    use objc2_foundation::{NSArray, NSDictionary, NSString, NSURL};
    use objc2_vision::{
        VNImageRequestHandler, VNRecognizeTextRequest, VNRequest, VNRequestTextRecognitionLevel,
    };

    autoreleasepool(|_| {
        let url = NSURL::fileURLWithPath(&NSString::from_str(&path.to_string_lossy()));
        let options = NSDictionary::<NSString, AnyObject>::new();
        let handler = unsafe {
            VNImageRequestHandler::initWithURL_options(
                VNImageRequestHandler::alloc(),
                &url,
                &options,
            )
        };
        let request = VNRecognizeTextRequest::new();
        let languages = NSArray::from_retained_slice(&[
            NSString::from_str("zh-Hans"),
            NSString::from_str("zh-Hant"),
            NSString::from_str("en-US"),
        ]);
        request.setRecognitionLanguages(&languages);
        request.setRecognitionLevel(VNRequestTextRecognitionLevel::Accurate);
        request.setUsesLanguageCorrection(true);
        request.setAutomaticallyDetectsLanguage(true);
        let super_request: objc2::rc::Retained<VNRequest> =
            request.clone().into_super().into_super();
        let requests = NSArray::from_retained_slice(&[super_request]);
        handler
            .performRequests_error(&requests)
            .map_err(|error| error.localizedDescription().to_string())?;
        let mut lines = Vec::new();
        if let Some(results) = request.results() {
            for observation in results.iter() {
                if let Some(candidate) = observation.topCandidates(1).firstObject() {
                    lines.push(candidate.string().to_string());
                }
            }
        }
        Ok(lines.join("\n"))
    })
}

#[cfg(not(target_os = "macos"))]
pub(crate) fn ocr_image(_path: &Path) -> Result<String, String> {
    Err("当前平台暂不支持本地图片 OCR".to_string())
}

/// 用系统文件管理器定位工作区内的文件或目录。
pub fn reveal_path(path: &Path) -> Result<(), FsError> {
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        command.arg("-R").arg(path);
        command
    };
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("explorer");
        command.arg("/select,").arg(path);
        command
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut command = {
        // Linux 文件管理器没有统一的“选中”参数，退化为打开所在目录。
        let target = if path.is_dir() {
            path
        } else {
            path.parent().unwrap_or(path)
        };
        let mut command = Command::new("xdg-open");
        command.arg(target);
        command
    };
    command
        .spawn()
        .map_err(|error| FsError::Reveal(error.to_string()))?;
    Ok(())
}

#[tauri::command]
pub async fn workspace_open_external(url: String) -> Result<(), String> {
    blocking(move || open_external(&url)).await
}

#[tauri::command]
pub async fn workspace_reveal(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    blocking(move || {
        let target = workspace.resolve(&path)?;
        reveal_path(&target)
    })
    .await
}
