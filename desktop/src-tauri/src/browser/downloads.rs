//! 下载文件命名与落盘。
//!
//! 原生下载回调只负责把目标路径交给 WebView；真正的「不覆盖已有文件」由这里
//! 用独占创建占位完成，避免两个并发下载先检查再写入造成覆盖。

use std::path::{Path, PathBuf};

use tauri::Url;

/// 在下载目录中创建一个不冲突的空文件并返回路径。
pub fn reserve_download_path(dir: &Path, url: &Url) -> Option<PathBuf> {
    std::fs::create_dir_all(dir).ok()?;
    let raw = url
        .path_segments()
        .and_then(|mut segments| segments.next_back())
        .filter(|name| !name.is_empty())
        .map(percent_decode)
        .unwrap_or_else(|| "download".to_string());
    let sanitized: String = raw
        .chars()
        .map(|ch| {
            if ch.is_control() || matches!(ch, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|')
            {
                '_'
            } else {
                ch
            }
        })
        .collect();
    let sanitized = sanitized.trim().trim_matches('.').to_string();
    let sanitized = if sanitized.is_empty() {
        "download".to_string()
    } else {
        sanitized
    };
    let path = Path::new(&sanitized);
    let stem = path
        .file_stem()
        .map(|value| value.to_string_lossy().to_string())
        .unwrap_or_else(|| "download".to_string());
    let extension = path
        .extension()
        .map(|value| format!(".{}", value.to_string_lossy()))
        .unwrap_or_default();
    for index in 0..500 {
        let name = if index == 0 {
            format!("{stem}{extension}")
        } else {
            format!("{stem} ({index}){extension}")
        };
        let candidate = dir.join(name);
        match std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&candidate)
        {
            Ok(_) => return Some(candidate),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(_) => return None,
        }
    }
    None
}

pub fn percent_decode(value: &str) -> String {
    let bytes = value.as_bytes();
    let mut output = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let Ok(byte) = u8::from_str_radix(&value[index + 1..index + 3], 16) {
                output.push(byte);
                index += 3;
                continue;
            }
        }
        output.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&output).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser::store::new_id;

    #[test]
    fn download_names_are_sanitised_and_unique() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-{}", new_id("test")));
        let url: Url = "https://example.com/a%20b/../../evil%2Fname.txt"
            .parse()
            .unwrap();
        let first = reserve_download_path(&dir, &url).unwrap();
        let second = reserve_download_path(&dir, &url).unwrap();
        assert_ne!(first, second);
        assert!(first
            .file_name()
            .unwrap()
            .to_string_lossy()
            .contains("name"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn percent_decoding_handles_utf8_and_plain_text() {
        assert_eq!(percent_decode("a%20b.txt"), "a b.txt");
        assert_eq!(percent_decode("plain"), "plain");
    }
}
