//! macOS 语义 Computer Use：窗口枚举、Accessibility 控件树与输入控制。
//!
//! 与截图识别方案不同，这里先用 AX 把界面读成结构化文本，再按元素或坐标操作，
//! 纯文本模型也能完成"看界面 → 点击 → 输入"的闭环。所有动作都由设备工具调用
//! 触发，服务端审批决定是否放行；运行时只负责校验参数、检查系统权限和执行。
//!
//! macOS 使用本机 Accessibility API；Windows/Linux 通过 agent-desktop 的原生
//! UI Automation / AT-SPI CLI 后端。未安装后端的平台不会向服务端声明这些工具。

use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Condvar, Mutex, OnceLock};

use serde_json::Value;

use crate::tools::ToolError;

pub const COMPUTER_LIST_WINDOWS: &str = "computer_list_windows";
pub const COMPUTER_UI_TREE: &str = "computer_ui_tree";
pub const COMPUTER_CLICK: &str = "computer_click";
pub const COMPUTER_TYPE: &str = "computer_type";
pub const COMPUTER_KEY: &str = "computer_key";
pub const COMPUTER_SCROLL: &str = "computer_scroll";
pub const COMPUTER_FOCUS_APP: &str = "computer_focus_app";

const TOOLS: [&str; 7] = [
    COMPUTER_LIST_WINDOWS,
    COMPUTER_UI_TREE,
    COMPUTER_CLICK,
    COMPUTER_TYPE,
    COMPUTER_KEY,
    COMPUTER_SCROLL,
    COMPUTER_FOCUS_APP,
];

pub fn is_computer_tool(name: &str) -> bool {
    TOOLS.contains(&name)
}

/// 本平台真正实现的 Computer Use 工具。
pub fn capabilities() -> Vec<&'static str> {
    #[cfg(target_os = "macos")]
    {
        TOOLS.to_vec()
    }
    #[cfg(not(target_os = "macos"))]
    {
        if external::available() {
            TOOLS.to_vec()
        } else {
            Vec::new()
        }
    }
}

/// 一次只允许一条电脑操作会话：多 Agent 并发时按到达顺序排队，
/// 避免两条输入序列交错写进同一个前台应用。
///
/// 排队必须可取消：会话结束后还留在队列里的点击属于已经消失的那次运行，
/// 重连后补投出去只会点到用户面前另一个界面。取消只影响排队中的动作，
/// 正在执行的动作继续做完并返回它自己的可知状态。
#[derive(Default)]
struct SessionState {
    busy: bool,
    /// 取消代次。排队时记下代次，醒来发现变了就直接放弃。
    epoch: u64,
}

fn session_state() -> &'static (Mutex<SessionState>, Condvar) {
    static STATE: OnceLock<(Mutex<SessionState>, Condvar)> = OnceLock::new();
    STATE.get_or_init(|| (Mutex::new(SessionState::default()), Condvar::new()))
}

/// 队列位置。Drop 时释放会话并唤醒下一个等待者。
struct SessionSlot;

impl Drop for SessionSlot {
    fn drop(&mut self) {
        let (lock, cvar) = session_state();
        let mut state = lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        state.busy = false;
        cvar.notify_all();
    }
}

fn acquire_session() -> Result<SessionSlot, ToolError> {
    let (lock, cvar) = session_state();
    let mut state = lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let epoch = state.epoch;
    while state.busy {
        state = cvar.wait(state).unwrap_or_else(|poisoned| poisoned.into_inner());
        if state.epoch != epoch {
            return Err(ToolError::Computer(
                "cancelled: 会话已取消，排队中的桌面操作不再投递".into(),
            ));
        }
    }
    state.busy = true;
    Ok(SessionSlot)
}

/// 取消所有排队中的桌面动作；正在执行的那一条不受影响。
pub fn cancel_pending() {
    let (lock, cvar) = session_state();
    let mut state = lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    state.epoch = state.epoch.wrapping_add(1);
    cvar.notify_all();
}

pub fn execute(tool: &str, arguments: &Value) -> Result<Value, ToolError> {
    let _session = acquire_session()?;
    #[cfg(target_os = "macos")]
    {
        imp::execute(tool, arguments)
    }
    #[cfg(not(target_os = "macos"))]
    {
        external::execute(tool, arguments)
    }
}

/// Windows/Linux adapter using the Apache-2.0 agent-desktop CLI. Commands are
/// passed as argv (never through a shell), and output stays bounded and private.
#[allow(dead_code)]
mod external {
    use std::process::{Command, Stdio};
    use std::sync::OnceLock;
    use std::thread;
    use std::time::Instant;

    use serde_json::Value;

    use super::*;

    const MAX_OUTPUT: usize = 220 * 1024;
    static AVAILABLE: OnceLock<bool> = OnceLock::new();

    fn binary() -> std::ffi::OsString {
        std::env::var_os("IPX_AGENT_DESKTOP_BIN").unwrap_or_else(|| "agent-desktop".into())
    }

    pub fn available() -> bool {
        *AVAILABLE.get_or_init(|| {
            Command::new(binary())
                .arg("version")
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .output()
                .map(|out| out.status.success())
                .unwrap_or(false)
        })
    }

    fn run(args: &[String], stdin: Option<&[u8]>) -> Result<Value, ToolError> {
        let mut child = Command::new(binary())
            .args(args)
            .stdin(if stdin.is_some() {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| ToolError::Computer(format!("无法启动 agent-desktop：{error}")))?;
        if let Some(input) = stdin {
            use std::io::Write;
            if let Some(mut pipe) = child.stdin.take() {
                pipe.write_all(input)
                    .map_err(|error| ToolError::Computer(format!("写入操作文本失败：{error}")))?;
            }
        }
        let started = Instant::now();
        while child
            .try_wait()
            .map_err(|error| ToolError::Computer(format!("检查 agent-desktop 状态失败：{error}")))?
            .is_none()
        {
            if started.elapsed().as_secs() >= 30 {
                let _ = child.kill();
                return Err(ToolError::Computer(
                    "agent-desktop 操作超过 30 秒，已终止".into(),
                ));
            }
            thread::sleep(std::time::Duration::from_millis(25));
        }
        let output = child
            .wait_with_output()
            .map_err(|error| ToolError::Computer(format!("等待 agent-desktop 失败：{error}")))?;
        if output.stdout.len() > MAX_OUTPUT {
            return Err(ToolError::Computer(
                "agent-desktop 输出超过 220 KiB 结果上限；请降低 max_depth 后重试".into(),
            ));
        }
        let payload: Value = serde_json::from_slice(&output.stdout)
            .map_err(|_| ToolError::Computer("agent-desktop 返回了无法解析的 JSON".into()))?;
        if !output.status.success() || payload.get("ok").and_then(Value::as_bool) == Some(false) {
            let code = payload
                .pointer("/error/code")
                .and_then(Value::as_str)
                .unwrap_or("ACTION_FAILED");
            let message = payload
                .pointer("/error/message")
                .and_then(Value::as_str)
                .unwrap_or("agent-desktop 操作失败");
            return Err(ToolError::Computer(format!("{code}: {message}")));
        }
        // Do not include stderr: native helpers may put diagnostics or desktop content there.
        Ok(payload)
    }

    fn string<'a>(args: &'a Value, key: &str) -> Option<&'a str> {
        args.get(key)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
    }

    fn coordinate(args: &Value, key: &str) -> Option<i64> {
        args.get(key)
            .and_then(Value::as_f64)
            .filter(|value| value.is_finite())
            .map(|value| value.round() as i64)
    }

    fn window_for_target(args: &Value) -> Result<Option<Value>, ToolError> {
        let list = run(&["list-windows".into()], None)?;
        let windows = list
            .get("data")
            .and_then(Value::as_array)
            .ok_or_else(|| ToolError::Computer("窗口列表格式错误".into()))?;
        if let Some(pid) = args.get("pid").and_then(Value::as_i64) {
            return windows
                .iter()
                .find(|window| window.get("pid").and_then(Value::as_i64) == Some(pid))
                .cloned()
                .map(Some)
                .ok_or_else(|| {
                    ToolError::Computer(format!(
                        "找不到进程 {pid} 的窗口；请先 computer_list_windows"
                    ))
                });
        }
        if let Some(index) = args.get("window_index").and_then(Value::as_u64) {
            return windows
                .get(index as usize)
                .cloned()
                .map(Some)
                .ok_or_else(|| {
                    ToolError::Computer(format!(
                        "窗口序号 {index} 不存在；请先 computer_list_windows"
                    ))
                });
        }
        Ok(None)
    }

    fn one_ref(value: &Value, refs: &mut Vec<String>) {
        match value {
            Value::Object(map) => {
                if let Some(reference) = map.get("ref_id").and_then(Value::as_str) {
                    refs.push(reference.to_string());
                }
                for child in map.values() {
                    one_ref(child, refs);
                }
            }
            Value::Array(items) => {
                for child in items {
                    one_ref(child, refs);
                }
            }
            _ => {}
        }
    }

    fn semantic_ref(args: &Value) -> Result<Option<String>, ToolError> {
        if let Some(reference) = string(args, "ref") {
            if reference.starts_with('@')
                && reference.contains(":e")
                && reference
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, '@' | ':' | '_' | '-'))
            {
                return Ok(Some(reference.to_string()));
            }
            return Err(ToolError::InvalidArgument(
                "ref 必须使用 computer_ui_tree 返回的元素引用".into(),
            ));
        }
        let role = string(args, "role");
        let name = string(args, "title");
        let description = string(args, "description");
        if role.is_none() && name.is_none() && description.is_none() {
            return Ok(None);
        }
        let mut find = vec!["find".into()];
        if let Some(window) = window_for_target(args)? {
            if let Some(id) = window.get("id").and_then(Value::as_str) {
                find.extend(["--window-id".into(), id.to_string()]);
            }
        }
        if let Some(role) = role {
            find.extend(["--role".into(), role.into()]);
        }
        if let Some(name) = name {
            find.extend(["--name".into(), name.into()]);
        }
        if let Some(description) = description {
            find.extend(["--description".into(), description.into()]);
        }
        if let Some(index) = args.get("occurrence").and_then(Value::as_u64) {
            find.extend(["--nth".into(), index.to_string()]);
        } else {
            find.extend(["--limit".into(), "2".into()]);
        }
        let result = run(&find, None)?;
        let mut refs = Vec::new();
        one_ref(&result, &mut refs);
        refs.sort();
        refs.dedup();
        match refs.as_slice() {
            [reference] => Ok(Some(reference.clone())),
            [] => Err(ToolError::Computer(
                "没有匹配的界面元素；请先重新读取控件树".into(),
            )),
            _ => Err(ToolError::Computer(
                "目标匹配多个界面元素，请传 occurrence 或精确 ref".into(),
            )),
        }
    }

    pub fn execute(tool: &str, args: &Value) -> Result<Value, ToolError> {
        match tool {
            COMPUTER_LIST_WINDOWS => {
                let mut result = run(&["list-windows".into()], None)?;
                if let Some(limit) = args.get("limit").and_then(Value::as_u64) {
                    if let Some(windows) = result.get_mut("data").and_then(Value::as_array_mut) {
                        windows.truncate(limit.clamp(1, 500) as usize);
                    }
                }
                Ok(result)
            }
            COMPUTER_UI_TREE => {
                let mut command = vec![
                    "snapshot".into(),
                    "--compact".into(),
                    "--include-bounds".into(),
                ];
                if let Some(window) = window_for_target(args)? {
                    if let Some(id) = window.get("id").and_then(Value::as_str) {
                        command.extend(["--window-id".into(), id.to_string()]);
                    }
                }
                command.extend([
                    "--max-depth".into(),
                    args.get("max_depth")
                        .and_then(Value::as_u64)
                        .unwrap_or(6)
                        .clamp(1, 10)
                        .to_string(),
                ]);
                run(&command, None)
            }
            COMPUTER_CLICK => {
                if let Some(reference) = semantic_ref(args)? {
                    let click_count = args
                        .get("click_count")
                        .and_then(Value::as_u64)
                        .unwrap_or(1)
                        .clamp(1, 3);
                    let button = string(args, "button").unwrap_or("left");
                    if button == "right" {
                        return run(&["--headed".into(), "right-click".into(), reference], None);
                    }
                    if click_count > 1 {
                        let command = if click_count == 2 {
                            "double-click"
                        } else {
                            "triple-click"
                        };
                        return run(&["--headed".into(), command.into(), reference], None);
                    }
                    return run(&["click".into(), reference.into()], None);
                }
                if let (Some(x), Some(y)) = (coordinate(args, "x"), coordinate(args, "y")) {
                    let mut command = vec![
                        "--headed".into(),
                        "mouse-click".into(),
                        "--xy".into(),
                        format!("{x},{y}"),
                    ];
                    if string(args, "button") == Some("right") {
                        command.extend(["--button".into(), "right".into()]);
                    }
                    if let Some(count) = args.get("click_count").and_then(Value::as_u64) {
                        command.extend(["--count".into(), count.clamp(1, 3).to_string()]);
                    }
                    return run(&command, None);
                }
                Err(ToolError::InvalidArgument(
                    "跨平台点击请先读取控件树并传入 ref".into(),
                ))
            }
            COMPUTER_TYPE => {
                let reference = semantic_ref(args)?.ok_or_else(|| {
                    ToolError::InvalidArgument(
                        "跨平台输入请先读取控件树并传入 ref 或唯一控件名称".into(),
                    )
                })?;
                let text = args.get("text").and_then(Value::as_str).ok_or_else(|| {
                    ToolError::InvalidArgument("argument 'text' is required".into())
                })?;
                let replace = args
                    .get("replace")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                let command = if replace { "set-value" } else { "type" };
                let mut argv = vec![command.into(), reference, "--stdin".into()];
                // Windows type uses physical keystrokes in agent-desktop; the
                // approved IPX tool call authorizes this foreground input path.
                if cfg!(target_os = "windows") && !replace {
                    argv.insert(0, "--headed".into());
                }
                run(&argv, Some(text.as_bytes()))
            }
            COMPUTER_KEY => {
                let keys = args.get("keys").and_then(Value::as_array).ok_or_else(|| {
                    ToolError::InvalidArgument("argument 'keys' is required".into())
                })?;
                if keys.is_empty() || keys.len() > 5 {
                    return Err(ToolError::InvalidArgument(
                        "keys must contain 1 to 5 items".into(),
                    ));
                }
                let parts: Vec<String> = keys
                    .iter()
                    .map(|key| {
                        let normalized = key.as_str().unwrap_or("").trim().to_ascii_lowercase();
                        match normalized.as_str() {
                            "cmd" | "command" | "meta" => "ctrl".to_string(),
                            "option" => "alt".to_string(),
                            other => other.to_string(),
                        }
                    })
                    .collect::<Vec<_>>();
                let allowed = [
                    "ctrl",
                    "shift",
                    "alt",
                    "enter",
                    "return",
                    "escape",
                    "tab",
                    "space",
                    "delete",
                    "backspace",
                    "up",
                    "down",
                    "left",
                    "right",
                    "home",
                    "end",
                    "pageup",
                    "pagedown",
                ];
                if parts.iter().any(|key| {
                    !allowed.contains(&key.as_str())
                        && !(key.len() == 1 && key.as_bytes()[0].is_ascii_alphanumeric())
                }) {
                    return Err(ToolError::InvalidArgument("key组合包含不支持的键".into()));
                }
                let combo = parts.join("+");
                run(&["press".into(), combo], None)
            }
            COMPUTER_SCROLL => {
                let dy = args.get("dy").and_then(Value::as_i64).unwrap_or(3);
                let dx = args.get("dx").and_then(Value::as_i64).unwrap_or(0);
                if let Some(reference) = string(args, "ref") {
                    let direction = if dy < 0 {
                        "down"
                    } else if dx < 0 {
                        "left"
                    } else if dx > 0 {
                        "right"
                    } else {
                        "up"
                    };
                    let amount = if dy != 0 {
                        dy.unsigned_abs()
                    } else {
                        dx.unsigned_abs()
                    }
                    .clamp(1, 200);
                    return run(
                        &[
                            "scroll".into(),
                            reference.into(),
                            "--direction".into(),
                            direction.into(),
                            "--amount".into(),
                            amount.to_string(),
                        ],
                        None,
                    );
                }
                let (Some(x), Some(y)) = (coordinate(args, "x"), coordinate(args, "y")) else {
                    return Err(ToolError::InvalidArgument(
                        "跨平台滚动需提供 ref 或 x/y 坐标".into(),
                    ));
                };
                run(
                    &[
                        "--headed".into(),
                        "mouse-wheel".into(),
                        "--x".into(),
                        x.to_string(),
                        "--y".into(),
                        y.to_string(),
                        "--dy".into(),
                        dy.to_string(),
                        "--dx".into(),
                        dx.to_string(),
                    ],
                    None,
                )
            }
            COMPUTER_FOCUS_APP => {
                let pid = args.get("pid").and_then(Value::as_i64).ok_or_else(|| {
                    ToolError::InvalidArgument("argument 'pid' is required".into())
                })?;
                let window = window_for_target(args)?
                    .ok_or_else(|| ToolError::Computer(format!("找不到进程 {pid} 的窗口")))?;
                let id = window
                    .get("id")
                    .and_then(Value::as_str)
                    .ok_or_else(|| ToolError::Computer("窗口缺少 ID".into()))?;
                run(
                    &[
                        "--headed".into(),
                        "focus-window".into(),
                        "--window-id".into(),
                        id.into(),
                    ],
                    None,
                )
            }
            _ => Err(ToolError::UnsupportedTool(tool.to_string())),
        }
    }
}

#[cfg(target_os = "macos")]
mod imp {
    use std::ffi::{c_char, c_void};
    use std::ptr;

    use core_foundation::base::TCFType;
    use core_foundation::boolean::CFBoolean;
    use core_foundation::string::CFString;
    use core_foundation_sys::array::{CFArrayGetCount, CFArrayGetValueAtIndex, CFArrayRef};
    use core_foundation_sys::base::{CFGetTypeID, CFRelease, CFTypeRef};
    use core_foundation_sys::dictionary::{CFDictionaryGetValueIfPresent, CFDictionaryRef};
    use core_foundation_sys::number::{
        kCFNumberSInt64Type, CFBooleanGetTypeID, CFNumberGetTypeID, CFNumberGetValue, CFNumberRef,
    };
    use core_foundation_sys::string::{CFStringGetTypeID, CFStringRef};
    use serde_json::{json, Map, Value};

    use super::*;

    // ---------------------------------------------------------------- 系统 API

    type AXUIElementRef = CFTypeRef;
    type CFBooleanRef = CFTypeRef;

    #[link(name = "CoreFoundation", kind = "framework")]
    extern "C" {
        fn CFBooleanGetValue(value: CFBooleanRef) -> u8;
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct CGPoint {
        x: f64,
        y: f64,
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct CGSize {
        width: f64,
        height: f64,
    }

    #[link(name = "ApplicationServices", kind = "framework")]
    extern "C" {
        fn AXUIElementCreateApplication(pid: i32) -> AXUIElementRef;
        fn AXUIElementCreateSystemWide() -> AXUIElementRef;
        fn AXUIElementCopyAttributeValue(
            element: AXUIElementRef,
            attribute: CFStringRef,
            value: *mut CFTypeRef,
        ) -> i32;
        fn AXUIElementCopyActionNames(element: AXUIElementRef, names: *mut CFArrayRef) -> i32;
        fn AXUIElementPerformAction(element: AXUIElementRef, action: CFStringRef) -> i32;
        fn AXUIElementSetAttributeValue(
            element: AXUIElementRef,
            attribute: CFStringRef,
            value: CFTypeRef,
        ) -> i32;
        fn AXUIElementGetPid(element: AXUIElementRef, pid: *mut i32) -> i32;
        fn AXUIElementCopyElementAtPosition(
            application: AXUIElementRef,
            x: f32,
            y: f32,
            element: *mut AXUIElementRef,
        ) -> i32;
        fn AXValueGetValue(value: CFTypeRef, kind: u32, out: *mut c_void) -> u8;
        fn AXIsProcessTrusted() -> u8;
    }

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGWindowListCopyWindowInfo(option: u32, relative: u32) -> CFArrayRef;
        fn CGEventCreateMouseEvent(
            source: CFTypeRef,
            kind: u32,
            position: CGPoint,
            button: u32,
        ) -> CFTypeRef;
        fn CGEventSourceCreate(state_id: i32) -> CFTypeRef;
        fn CGEventCreateKeyboardEvent(source: CFTypeRef, key: u16, down: bool) -> CFTypeRef;
        fn CGEventCreateScrollWheelEvent2(
            source: CFTypeRef,
            units: u32,
            wheel_count: u32,
            wheel1: i32,
            wheel2: i32,
            wheel3: i32,
        ) -> CFTypeRef;
        fn CGEventSetFlags(event: CFTypeRef, flags: u64);
        fn CGEventSetIntegerValueField(event: CFTypeRef, field: u32, value: i64);
        fn CGEventSetLocation(event: CFTypeRef, location: CGPoint);
        fn CGEventKeyboardSetUnicodeString(event: CFTypeRef, length: usize, text: *const u16);
        fn CGEventPostToPid(pid: i32, event: CFTypeRef);
        fn CGEventPost(tap: u32, event: CFTypeRef);
        fn CGEventSetDoubleValueField(event: CFTypeRef, field: u32, value: f64);
        fn CGEventSetTimestamp(event: CFTypeRef, timestamp: u64);
        fn CGWarpMouseCursorPosition(point: CGPoint) -> i32;
        fn CGEventCreate(source: CFTypeRef) -> CFTypeRef;
        fn CGEventGetLocation(event: CFTypeRef) -> CGPoint;
    }

    extern "C" {
        fn mach_absolute_time() -> u64;
        fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    }

    const RTLD_DEFAULT: *mut c_void = -2isize as *mut c_void;

    const AX_VALUE_CGPOINT: u32 = 1;
    const AX_VALUE_CGSIZE: u32 = 2;

    const WINDOW_LIST_ON_SCREEN: u32 = 1;
    const WINDOW_LIST_EXCLUDE_DESKTOP: u32 = 16;

    const MOUSE_LEFT_DOWN: u32 = 1;
    const MOUSE_LEFT_UP: u32 = 2;
    const MOUSE_RIGHT_DOWN: u32 = 3;
    const MOUSE_RIGHT_UP: u32 = 4;
    const MOUSE_MOVED: u32 = 5;

    /// CGEventField：合成鼠标事件时把事件路由到目标窗口，而不是全局命中测试。
    /// 参考 cc-haha 的 WindowTargetedEvent：Chromium/CEF 应用按事件声称的窗口
    /// 路由输入，没有窗口号的事件会被直接丢弃。
    const WINDOW_UNDER_POINTER: u32 = 91;
    const WINDOW_UNDER_POINTER_CAN_HANDLE: u32 = 92;
    const MOUSE_EVENT_NUMBER: u32 = 0;
    const MOUSE_EVENT_CLICK_STATE: u32 = 1;
    const MOUSE_EVENT_PRESSURE: u32 = 2;
    const MOUSE_EVENT_BUTTON_NUMBER: u32 = 3;
    const MOUSE_EVENT_SUBTYPE: u32 = 7;
    /// 滚轮事件的窗口号（非公开常量，参考实现用字面量 51）。
    const SCROLL_WINDOW_NUMBER: u32 = 51;

    /// 同一击的 down/up 必须共享事件号，AppKit 才会把它们配成一次点击。
    static EVENT_NUMBER: AtomicI64 = AtomicI64::new(0);

    fn next_event_number() -> i64 {
        let value = EVENT_NUMBER.fetch_add(1, Ordering::Relaxed) & 0x7fff_ffff;
        if value < 1 {
            1
        } else {
            value
        }
    }

    /// 私有 SPI：把全局坐标换算成窗口内坐标写进事件。取不到时降级为
    /// 仍然带窗口号的普通事件，而不是失败。
    type SetWindowLocation = extern "C" fn(CFTypeRef, CGPoint);

    static SET_WINDOW_LOCATION: OnceLock<Option<SetWindowLocation>> = OnceLock::new();

    fn set_window_location(event: CFTypeRef, local: CGPoint) {
        let resolved = SET_WINDOW_LOCATION.get_or_init(|| unsafe {
            let symbol = dlsym(
                RTLD_DEFAULT,
                b"CGEventSetWindowLocation\0".as_ptr() as *const c_char,
            );
            if symbol.is_null() {
                None
            } else {
                Some(std::mem::transmute::<*mut c_void, SetWindowLocation>(
                    symbol,
                ))
            }
        });
        if let Some(call) = resolved {
            call(event, local);
        }
    }

    #[derive(Clone, Copy)]
    struct WindowRef {
        pid: i32,
        id: i64,
        x: f64,
        y: f64,
        width: f64,
        height: f64,
    }

    impl WindowRef {
        fn contains(&self, x: f64, y: f64) -> bool {
            x >= self.x && x < self.x + self.width && y >= self.y && y < self.y + self.height
        }
    }

    /// 给鼠标事件盖上窗口身份：窗口号（字段 91/92）、子类型、按压值，
    /// 以及窗口内坐标（私有 SPI）。缺窗口时保持朴素事件，交给调用方兜底。
    fn stamp_mouse_event(event: CFTypeRef, point: CGPoint, window: Option<WindowRef>) {
        if std::env::var("IPX_CU_PLAIN").ok().as_deref() == Some("1") {
            return;
        }
        let Some(window) = window else { return };
        if window.id <= 0 {
            return;
        }
        unsafe {
            CGEventSetIntegerValueField(event, MOUSE_EVENT_SUBTYPE, 3);
            CGEventSetIntegerValueField(event, WINDOW_UNDER_POINTER, window.id);
            CGEventSetIntegerValueField(event, WINDOW_UNDER_POINTER_CAN_HANDLE, window.id);
            CGEventSetDoubleValueField(event, MOUSE_EVENT_PRESSURE, 1.0);
        }
        set_window_location(
            event,
            CGPoint {
                x: point.x - window.x,
                y: point.y - window.y,
            },
        );
    }

    const FLAG_SHIFT: u64 = 0x0002_0000;
    const FLAG_CONTROL: u64 = 0x0004_0000;
    const FLAG_OPTION: u64 = 0x0008_0000;
    const FLAG_COMMAND: u64 = 0x0010_0000;

    const MAX_TEXT_CHARS: usize = 4_000;

    /// `AXUIElementCopyAttributeValue` 的返回值由调用方持有，必须 CFRelease。
    struct Owned(CFTypeRef);

    impl Drop for Owned {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe { CFRelease(self.0) };
            }
        }
    }

    fn permission_error() -> ToolError {
        ToolError::Computer(
            "辅助功能权限未开启：请在 系统设置 → 隐私与安全性 → 辅助功能 中允许 Pegasus，然后重试"
                .to_string(),
        )
    }

    fn require_accessibility() -> Result<(), ToolError> {
        if unsafe { AXIsProcessTrusted() } == 0 {
            Err(permission_error())
        } else {
            Ok(())
        }
    }

    fn cf_string(value: &str) -> CFString {
        CFString::new(value)
    }

    fn as_string(value: CFTypeRef) -> Option<String> {
        if value.is_null() || unsafe { CFGetTypeID(value) } != unsafe { CFStringGetTypeID() } {
            return None;
        }
        let text = unsafe { CFString::wrap_under_get_rule(value as CFStringRef) };
        Some(text.to_string())
    }

    fn as_i64(value: CFTypeRef) -> Option<i64> {
        if value.is_null() || unsafe { CFGetTypeID(value) } != unsafe { CFNumberGetTypeID() } {
            return None;
        }
        let mut number: i64 = 0;
        let ok = unsafe {
            CFNumberGetValue(
                value as CFNumberRef,
                kCFNumberSInt64Type,
                &mut number as *mut i64 as *mut c_void,
            )
        };
        ok.then_some(number)
    }

    fn as_bool(value: CFTypeRef) -> Option<bool> {
        // 不能直接把任意 CFType 当 CFBoolean 传：部分应用在这些属性上返回
        // 数字或字符串，CFBooleanGetValue 收到错误类型会抛 Objective-C 异常，
        // 而异常穿过 Rust 栈帧会直接 abort 整个桌面端进程。
        if value.is_null() || unsafe { CFGetTypeID(value) } != unsafe { CFBooleanGetTypeID() } {
            return None;
        }
        Some(unsafe { CFBooleanGetValue(value as CFBooleanRef) } != 0)
    }

    fn dict_value(dict: CFDictionaryRef, key: &str) -> Option<CFTypeRef> {
        if dict.is_null() {
            return None;
        }
        let key = cf_string(key);
        let mut value: CFTypeRef = ptr::null();
        let found = unsafe {
            CFDictionaryGetValueIfPresent(
                dict,
                key.as_concrete_TypeRef() as *const c_void,
                &mut value,
            )
        };
        (found != 0 && !value.is_null()).then_some(value)
    }

    fn ax_attr(element: AXUIElementRef, name: &str) -> Option<Owned> {
        let attribute = cf_string(name);
        let mut value: CFTypeRef = ptr::null();
        let status = unsafe {
            AXUIElementCopyAttributeValue(element, attribute.as_concrete_TypeRef(), &mut value)
        };
        (status == 0 && !value.is_null()).then_some(Owned(value))
    }

    fn ax_string(element: AXUIElementRef, name: &str) -> Option<String> {
        ax_attr(element, name).and_then(|value| as_string(value.0))
    }

    fn ax_bool(element: AXUIElementRef, name: &str) -> Option<bool> {
        ax_attr(element, name).and_then(|value| as_bool(value.0))
    }

    fn ax_point(element: AXUIElementRef, name: &str) -> Option<CGPoint> {
        let value = ax_attr(element, name)?;
        let mut point = CGPoint::default();
        let ok = unsafe {
            AXValueGetValue(
                value.0,
                AX_VALUE_CGPOINT,
                &mut point as *mut CGPoint as *mut c_void,
            )
        };
        (ok != 0).then_some(point)
    }

    fn ax_size(element: AXUIElementRef, name: &str) -> Option<CGSize> {
        let value = ax_attr(element, name)?;
        let mut size = CGSize::default();
        let ok = unsafe {
            AXValueGetValue(
                value.0,
                AX_VALUE_CGSIZE,
                &mut size as *mut CGSize as *mut c_void,
            )
        };
        (ok != 0).then_some(size)
    }

    fn ax_actions(element: AXUIElementRef) -> Vec<String> {
        let mut names: CFArrayRef = ptr::null();
        if unsafe { AXUIElementCopyActionNames(element, &mut names) } != 0 || names.is_null() {
            return Vec::new();
        }
        let owned = Owned(names as CFTypeRef);
        let count = unsafe { CFArrayGetCount(owned.0 as CFArrayRef) }.max(0);
        (0..count)
            .filter_map(|index| {
                let item = unsafe { CFArrayGetValueAtIndex(owned.0 as CFArrayRef, index as isize) };
                as_string(item)
            })
            .collect()
    }

    fn array_items(array: CFTypeRef) -> Vec<CFTypeRef> {
        if array.is_null() {
            return Vec::new();
        }
        let count = unsafe { CFArrayGetCount(array as CFArrayRef) }.max(0);
        (0..count)
            .map(|index| unsafe { CFArrayGetValueAtIndex(array as CFArrayRef, index as isize) })
            .filter(|item| !item.is_null())
            .collect()
    }

    // ---------------------------------------------------------------- 前台应用

    fn focused_app() -> Option<Owned> {
        let system = unsafe { AXUIElementCreateSystemWide() };
        if system.is_null() {
            return None;
        }
        let _system = Owned(system);
        ax_attr(system, "AXFocusedApplication")
    }

    fn app_element(pid: Option<i32>) -> Result<Owned, ToolError> {
        if let Some(pid) = pid {
            let app = unsafe { AXUIElementCreateApplication(pid) };
            return (!app.is_null())
                .then_some(Owned(app))
                .ok_or_else(|| ToolError::InvalidArgument(format!("unknown pid {pid}")));
        }
        focused_app().ok_or_else(|| {
            ToolError::Computer("没有可操作的前台应用，请先打开目标应用或显式传入 pid".to_string())
        })
    }

    fn pid_of(element: AXUIElementRef) -> Option<i32> {
        let mut pid: i32 = 0;
        (unsafe { AXUIElementGetPid(element, &mut pid) } == 0).then_some(pid)
    }

    fn app_windows(app: AXUIElementRef) -> Vec<Owned> {
        ax_attr(app, "AXWindows")
            .map(|value| {
                array_items(value.0)
                    .into_iter()
                    .map(|item| {
                        // AXChildren/AXWindows 里的元素是借用的，延长生命周期后再用。
                        unsafe { core_foundation_sys::base::CFRetain(item) };
                        Owned(item)
                    })
                    .collect()
            })
            .unwrap_or_default()
    }

    // ---------------------------------------------------------------- 参数

    fn arguments_map(arguments: &Value) -> Result<&Map<String, Value>, ToolError> {
        arguments.as_object().ok_or_else(|| {
            ToolError::InvalidArgument("arguments must be a JSON object".to_string())
        })
    }

    fn optional_string(arguments: &Map<String, Value>, key: &str) -> Option<String> {
        arguments
            .get(key)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|text| !text.is_empty())
            .map(str::to_string)
    }

    fn optional_i64(arguments: &Map<String, Value>, key: &str) -> Option<i64> {
        arguments.get(key).and_then(Value::as_i64)
    }

    fn require_f64(arguments: &Map<String, Value>, key: &str) -> Result<f64, ToolError> {
        arguments
            .get(key)
            .and_then(Value::as_f64)
            .filter(|value| value.is_finite())
            .ok_or_else(|| {
                ToolError::InvalidArgument(format!("argument '{key}' must be a finite number"))
            })
    }

    fn optional_pid(arguments: &Map<String, Value>) -> Option<i32> {
        arguments
            .get("pid")
            .and_then(Value::as_i64)
            .filter(|pid| *pid > 0 && *pid <= i32::MAX as i64)
            .map(|pid| pid as i32)
    }

    // ---------------------------------------------------------------- 窗口

    pub(super) fn execute(tool: &str, arguments: &Value) -> Result<Value, ToolError> {
        let map = arguments_map(arguments)?;
        match tool {
            COMPUTER_LIST_WINDOWS => list_windows(map),
            COMPUTER_UI_TREE => {
                require_accessibility()?;
                ui_tree(map)
            }
            COMPUTER_CLICK => {
                require_accessibility()?;
                click(map)
            }
            COMPUTER_TYPE => {
                require_accessibility()?;
                type_text(map)
            }
            COMPUTER_KEY => {
                require_accessibility()?;
                press_keys(map)
            }
            COMPUTER_SCROLL => {
                require_accessibility()?;
                scroll(map)
            }
            COMPUTER_FOCUS_APP => {
                require_accessibility()?;
                focus_app(map)
            }
            other => Err(ToolError::UnsupportedTool(other.to_string())),
        }
    }

    fn list_windows(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let include_system = map
            .get("include_system")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let limit = optional_i64(map, "limit").unwrap_or(80).clamp(1, 500) as usize;
        let array = unsafe {
            CGWindowListCopyWindowInfo(WINDOW_LIST_ON_SCREEN | WINDOW_LIST_EXCLUDE_DESKTOP, 0)
        };
        if array.is_null() {
            return Ok(json!({"windows": [], "count": 0}));
        }
        let owned = Owned(array as CFTypeRef);
        let mut windows = Vec::new();
        for item in array_items(owned.0) {
            let layer = dict_value(item as CFDictionaryRef, "kCGWindowLayer")
                .and_then(as_i64)
                .unwrap_or(0);
            if !include_system && layer != 0 {
                continue;
            }
            let owner = dict_value(item as CFDictionaryRef, "kCGWindowOwnerName")
                .and_then(as_string)
                .unwrap_or_default();
            let title = dict_value(item as CFDictionaryRef, "kCGWindowName")
                .and_then(as_string)
                .unwrap_or_default();
            if owner.is_empty() {
                continue;
            }
            let number = dict_value(item as CFDictionaryRef, "kCGWindowNumber")
                .and_then(as_i64)
                .unwrap_or(0);
            let pid = dict_value(item as CFDictionaryRef, "kCGWindowOwnerPID")
                .and_then(as_i64)
                .unwrap_or(0);
            let bounds = dict_value(item as CFDictionaryRef, "kCGWindowBounds")
                .and_then(|value| {
                    let dict = value as CFDictionaryRef;
                    Some(json!({
                        "x": dict_value(dict, "X").and_then(as_i64).unwrap_or(0),
                        "y": dict_value(dict, "Y").and_then(as_i64).unwrap_or(0),
                        "width": dict_value(dict, "Width").and_then(as_i64).unwrap_or(0),
                        "height": dict_value(dict, "Height").and_then(as_i64).unwrap_or(0),
                    }))
                })
                .unwrap_or(Value::Null);
            windows.push(json!({
                "window_id": number,
                "pid": pid,
                "app": owner,
                "title": title,
                "layer": layer,
                "bounds": bounds,
            }));
            if windows.len() >= limit {
                break;
            }
        }
        Ok(json!({"windows": windows, "count": windows.len()}))
    }

    fn truncate(text: &str, limit: usize) -> String {
        if text.chars().count() <= limit {
            return text.to_string();
        }
        let mut out: String = text.chars().take(limit).collect();
        out.push('…');
        out
    }

    // ------------------------------------------------------------ 观察快照

    /// 一次观察的代次。动作可以带上 `snapshot_id`：如果界面在观察之后变过，
    /// 代次就对不上，动作必须先重新观察再投递，而不是拿旧目标盲目重放。
    const SNAPSHOT_TTL: std::time::Duration = std::time::Duration::from_secs(120);

    #[derive(Clone, Debug)]
    struct Snapshot {
        id: String,
        generation: u64,
        observed_at: std::time::Instant,
    }

    static SNAPSHOTS: OnceLock<Mutex<std::collections::HashMap<i32, Snapshot>>> = OnceLock::new();
    static SNAPSHOT_SEQ: AtomicI64 = AtomicI64::new(0);

    fn snapshots() -> &'static Mutex<std::collections::HashMap<i32, Snapshot>> {
        SNAPSHOTS.get_or_init(|| Mutex::new(std::collections::HashMap::new()))
    }

    fn issue_snapshot(pid: i32) -> Snapshot {
        let generation = SNAPSHOT_SEQ.fetch_add(1, Ordering::Relaxed) as u64 + 1;
        let snapshot = Snapshot {
            id: format!("{pid}:{generation}"),
            generation,
            observed_at: std::time::Instant::now(),
        };
        if let Ok(mut map) = snapshots().lock() {
            map.insert(pid, snapshot.clone());
        }
        snapshot
    }

    /// 动作已经投递：这条观察作废。下一次带快照的动作必须先重新观察，
    /// 否则就是把「操作前的界面」当成「操作后的界面」。
    fn invalidate_snapshot(pid: i32) {
        if let Ok(mut map) = snapshots().lock() {
            map.remove(&pid);
        }
    }

    /// 校验动作携带的快照；`Err` 表示快照失效，调用方必须要求重新观察。
    fn require_fresh_snapshot(
        map: &Map<String, Value>,
        pid: i32,
    ) -> Result<Option<Snapshot>, ToolError> {
        let Some(raw) = optional_string(map, "snapshot_id") else {
            return Ok(None);
        };
        let raw = raw.trim().to_string();
        if raw.is_empty() {
            return Ok(None);
        }
        let current = snapshots()
            .lock()
            .ok()
            .and_then(|map| map.get(&pid).cloned());
        let Some(current) = current else {
            return Err(ToolError::Computer(format!(
                "stale_target: 没有可用于 pid={pid} 的观察，请先调用 computer_ui_tree 重新观察（snapshot_id={raw}）"
            )));
        };
        if current.id != raw {
            return Err(ToolError::Computer(format!(
                "stale_target: 界面在观察后已变化，快照 {raw} 已失效，请重新观察后再操作"
            )));
        }
        if current.observed_at.elapsed() > SNAPSHOT_TTL {
            return Err(ToolError::Computer(format!(
                "stale_target: 快照 {raw} 已超过 {}s，请重新观察后再操作",
                SNAPSHOT_TTL.as_secs()
            )));
        }
        Ok(Some(current))
    }

    /// 一次动作的回执：`dispatched_unverified` 表示"已投递、未核验"。
    /// 运行时不会自己重放，也不会声称已经确认了界面结果。
    fn receipt(pid: i32, snapshot: Option<&Snapshot>, mut payload: Map<String, Value>) -> Value {
        payload.insert("status".into(), json!("dispatched_unverified"));
        payload.insert("pid".into(), json!(pid));
        if let Some(snapshot) = snapshot {
            payload.insert("snapshot_id".into(), json!(snapshot.id));
            payload.insert("snapshot_generation".into(), json!(snapshot.generation));
        }
        Value::Object(payload)
    }

    struct TreeOptions {
        max_depth: usize,
        max_nodes: usize,
        budget: usize,
    }

    fn node_value(element: AXUIElementRef, options: &mut TreeOptions, depth: usize) -> Value {
        let role = ax_string(element, "AXRole").unwrap_or_default();
        let subrole = ax_string(element, "AXSubrole").unwrap_or_default();
        let title = ax_string(element, "AXTitle").unwrap_or_default();
        let description = ax_string(element, "AXDescription").unwrap_or_default();
        let value = ax_attr(element, "AXValue").and_then(|owned| {
            as_string(owned.0).or_else(|| as_i64(owned.0).map(|v| v.to_string()))
        });
        let mut node = Map::new();
        node.insert("role".into(), json!(role));
        if !subrole.is_empty() {
            node.insert("subrole".into(), json!(subrole));
        }
        if !title.is_empty() {
            node.insert("title".into(), json!(truncate(&title, 120)));
        }
        if !description.is_empty() {
            node.insert("description".into(), json!(truncate(&description, 120)));
        }
        if let Some(value) = value.filter(|text| !text.is_empty()) {
            node.insert("value".into(), json!(truncate(&value, 160)));
        }
        if let Some(point) = ax_point(element, "AXPosition") {
            node.insert("x".into(), json!(point.x.round() as i64));
            node.insert("y".into(), json!(point.y.round() as i64));
        }
        if let Some(size) = ax_size(element, "AXSize") {
            node.insert("width".into(), json!(size.width.round() as i64));
            node.insert("height".into(), json!(size.height.round() as i64));
        }
        if let Some(enabled) = ax_bool(element, "AXEnabled") {
            node.insert("enabled".into(), json!(enabled));
        }
        if ax_bool(element, "AXFocused") == Some(true) {
            node.insert("focused".into(), json!(true));
        }
        let actions = ax_actions(element);
        if !actions.is_empty() {
            node.insert("actions".into(), json!(actions));
        }
        if depth < options.max_depth && options.budget < options.max_nodes {
            if let Some(children) = ax_attr(element, "AXChildren") {
                let mut list = Vec::new();
                for child in array_items(children.0) {
                    if options.budget >= options.max_nodes {
                        node.insert("truncated".into(), json!(true));
                        break;
                    }
                    options.budget += 1;
                    list.push(node_value(child, options, depth + 1));
                }
                if !list.is_empty() {
                    node.insert("children".into(), json!(list));
                }
            }
        }
        Value::Object(node)
    }

    fn ui_tree(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let app = app_element(optional_pid(map))?;
        let windows = app_windows(app.0);
        if windows.is_empty() {
            return Err(ToolError::Computer(
                "目标应用没有可读取的窗口，请确认应用已打开且未最小化".to_string(),
            ));
        }
        let index = optional_i64(map, "window_index").unwrap_or(0).max(0) as usize;
        let window = windows.get(index.min(windows.len() - 1)).expect("window");
        let title = ax_string(window.0, "AXTitle").unwrap_or_default();
        let mut options = TreeOptions {
            max_depth: optional_i64(map, "max_depth").unwrap_or(4).clamp(1, 10) as usize,
            max_nodes: optional_i64(map, "max_nodes").unwrap_or(200).clamp(1, 600) as usize,
            budget: 0,
        };
        let root = node_value(window.0, &mut options, 0);
        let pid = pid_of(app.0)
            .ok_or_else(|| ToolError::Computer("无法读取目标应用的进程 ID".to_string()))?;
        // 每次观察都发一个新代次：动作带上它，才能在界面变化后拒绝执行。
        let snapshot = issue_snapshot(pid);
        Ok(json!({
            "pid": pid,
            "window_index": index,
            "window_title": title,
            "node_count": options.budget,
            "snapshot_id": snapshot.id,
            "snapshot_generation": snapshot.generation,
            "snapshot_ttl_ms": SNAPSHOT_TTL.as_millis() as u64,
            "tree": root,
        }))
    }

    // ---------------------------------------------------------------- 点击

    /// 事件只投递给目标进程：不移动真实指针，也不进入全局 HID 输入流。
    fn post_to(event: CFTypeRef, pid: i32) {
        unsafe { CGEventPostToPid(pid, event) };
    }

    /// 当前前台进程：键盘事件按 pid 定向投递，避免经过全局输入流。
    fn focused_app_pid() -> Option<i32> {
        let system = unsafe { AXUIElementCreateSystemWide() };
        if system.is_null() {
            return None;
        }
        let _system = Owned(system);
        let app = ax_attr(system, "AXFocusedApplication")?;
        pid_of(app.0).filter(|pid| *pid > 0)
    }

    fn keyboard_target() -> Result<i32, ToolError> {
        focused_app_pid()
            .ok_or_else(|| ToolError::Computer("没有聚焦的应用，无法定向发送键盘事件".to_string()))
    }

    /// 坐标最前面的窗口：用于归属进程与事件路由。
    fn window_at(x: f64, y: f64) -> Option<WindowRef> {
        let array = unsafe {
            CGWindowListCopyWindowInfo(WINDOW_LIST_ON_SCREEN | WINDOW_LIST_EXCLUDE_DESKTOP, 0)
        };
        if array.is_null() {
            return None;
        }
        let owned = Owned(array as CFTypeRef);
        for item in array_items(owned.0) {
            let dict = item as CFDictionaryRef;
            // 只认普通层级的窗口：Dock / 菜单栏等系统层窗口覆盖全屏，
            // 把它们当成命中目标会让坐标点击永远落到系统进程上。
            if dict_value(dict, "kCGWindowLayer")
                .and_then(as_i64)
                .unwrap_or(0)
                != 0
            {
                continue;
            }
            let pid = dict_value(dict, "kCGWindowOwnerPID")
                .and_then(as_i64)
                .unwrap_or(0);
            if pid <= 0 {
                continue;
            }
            let bounds = match dict_value(dict, "kCGWindowBounds") {
                Some(value) => value as CFDictionaryRef,
                None => continue,
            };
            let window = WindowRef {
                pid: pid as i32,
                id: dict_value(dict, "kCGWindowNumber")
                    .and_then(as_i64)
                    .unwrap_or(0),
                x: dict_value(bounds, "X").and_then(as_i64).unwrap_or(0) as f64,
                y: dict_value(bounds, "Y").and_then(as_i64).unwrap_or(0) as f64,
                width: dict_value(bounds, "Width").and_then(as_i64).unwrap_or(0) as f64,
                height: dict_value(bounds, "Height").and_then(as_i64).unwrap_or(0) as f64,
            };
            if window.width <= 1.0 || window.height <= 1.0 {
                continue;
            }
            if window.contains(x, y) {
                return Some(window);
            }
        }
        None
    }

    fn pid_at(x: f64, y: f64) -> Option<i32> {
        window_at(x, y).map(|window| window.pid)
    }

    /// 指定进程在坐标下的窗口。窗口被其它应用遮挡时依然能找到——
    /// 参考实现用它判断目标是否在当前 Space 上可见，可见才允许 AX 命中。
    fn window_for_pid_at(pid: i32, x: f64, y: f64) -> Option<WindowRef> {
        let array = unsafe {
            CGWindowListCopyWindowInfo(WINDOW_LIST_ON_SCREEN | WINDOW_LIST_EXCLUDE_DESKTOP, 0)
        };
        if array.is_null() {
            return None;
        }
        let owned = Owned(array as CFTypeRef);
        for item in array_items(owned.0) {
            let dict = item as CFDictionaryRef;
            if dict_value(dict, "kCGWindowOwnerPID")
                .and_then(as_i64)
                .unwrap_or(0)
                != pid as i64
            {
                continue;
            }
            let bounds = match dict_value(dict, "kCGWindowBounds") {
                Some(value) => value as CFDictionaryRef,
                None => continue,
            };
            let window = WindowRef {
                pid,
                id: dict_value(dict, "kCGWindowNumber")
                    .and_then(as_i64)
                    .unwrap_or(0),
                x: dict_value(bounds, "X").and_then(as_i64).unwrap_or(0) as f64,
                y: dict_value(bounds, "Y").and_then(as_i64).unwrap_or(0) as f64,
                width: dict_value(bounds, "Width").and_then(as_i64).unwrap_or(0) as f64,
                height: dict_value(bounds, "Height").and_then(as_i64).unwrap_or(0) as f64,
            };
            if window.width <= 1.0 || window.height <= 1.0 {
                continue;
            }
            if window.contains(x, y) {
                return Some(window);
            }
        }
        None
    }

    /// 目标进程在坐标下的 AX 元素；命中测试按该进程自己的窗口顺序进行，
    /// 所以目标被其它应用遮挡时仍能拿到真实控件。
    fn element_at(pid: i32, x: f64, y: f64) -> Option<Owned> {
        let app = unsafe { AXUIElementCreateApplication(pid) };
        if app.is_null() {
            return None;
        }
        let app = Owned(app);
        let mut element: AXUIElementRef = ptr::null();
        let status =
            unsafe { AXUIElementCopyElementAtPosition(app.0, x as f32, y as f32, &mut element) };
        (status == 0 && !element.is_null()).then_some(Owned(element))
    }

    /// 建一次鼠标事件。窗口身份（字段 91/92、子类型、窗口内坐标）沿用
    /// 参考 cc-haha 的 WindowTargetedEvent：Chromium/CEF 按事件声称的窗口
    /// 路由输入，没有窗口号的事件会被丢弃。
    fn make_mouse_event(
        kind: u32,
        point: CGPoint,
        button: u32,
        click_state: i64,
        event_number: i64,
        window: Option<WindowRef>,
    ) -> Option<CFTypeRef> {
        // 参考实现用 HIDSystemState 源构造事件；私有源的事件跨进程投递
        // 会被窗口服务器丢弃。
        let event = unsafe {
            let source = CGEventSourceCreate(1);
            let event = CGEventCreateMouseEvent(source, kind, point, button);
            if !source.is_null() {
                CFRelease(source);
            }
            event
        };
        if event.is_null() {
            return None;
        }
        unsafe {
            CGEventSetLocation(event, point);
            CGEventSetIntegerValueField(event, MOUSE_EVENT_NUMBER, event_number);
            CGEventSetIntegerValueField(event, MOUSE_EVENT_BUTTON_NUMBER, button as i64);
            if click_state > 0 {
                CGEventSetIntegerValueField(event, MOUSE_EVENT_CLICK_STATE, click_state);
            }
            stamp_mouse_event(event, point, window);
        }
        Some(event)
    }

    /// 事件投递方式。
    #[derive(Clone, Copy, PartialEq)]
    enum PostMode {
        /// 定向投递到进程：不移动真实指针；本进程内有效。
        Pid,
        /// 走系统 HID 输入流：跨进程可用，但会移动真实指针（调用方负责恢复）。
        Hid,
    }

    fn current_pointer_location() -> Option<CGPoint> {
        unsafe {
            let snapshot = CGEventCreate(ptr::null());
            if snapshot.is_null() {
                return None;
            }
            let location = CGEventGetLocation(snapshot);
            CFRelease(snapshot);
            Some(location)
        }
    }

    /// 与参考实现一致：合成事件按 run loop 顺序投递，时间戳在投递前刷新。
    /// 本机验证：跨进程 postToPid 的鼠标事件会被系统丢弃，只有 HID 通道
    /// 能真正落到目标应用，所以跨进程点击改用 Hid 并在外层恢复指针。
    fn post_mouse(event: CFTypeRef, pid: i32, mode: PostMode) {
        unsafe {
            CGEventSetTimestamp(event, mach_absolute_time());
            match mode {
                PostMode::Pid => CGEventPostToPid(pid, event),
                PostMode::Hid => CGEventPost(0, event),
            }
        }
    }

    /// 目标窗口被其它应用遮挡时，HID 点击会落到最前面的窗口上。
    /// 先激活目标应用把它带到前台，仍被遮挡就失败关闭。
    fn ensure_window_on_top(
        pid: i32,
        x: f64,
        y: f64,
        window: Option<WindowRef>,
    ) -> Result<(), ToolError> {
        if window_at(x, y).map(|hit| hit.pid == pid).unwrap_or(false) {
            return Ok(());
        }
        let app = unsafe { AXUIElementCreateApplication(pid) };
        if app.is_null() {
            return Err(ToolError::Computer("目标进程已退出".to_string()));
        }
        let app = Owned(app);
        let status = unsafe {
            AXUIElementSetAttributeValue(
                app.0,
                cf_string("AXFrontmost").as_concrete_TypeRef(),
                CFBoolean::true_value().as_CFTypeRef(),
            )
        };
        if status != 0 {
            return Err(ToolError::Computer(format!(
                "无法激活目标应用，错误码 {status}"
            )));
        }
        if let Some(target) = window {
            if let Some(element) = window_element(pid, target.id) {
                let action = cf_string("AXRaise");
                unsafe { AXUIElementPerformAction(element.0, action.as_concrete_TypeRef()) };
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(150));
        if window_at(x, y).map(|hit| hit.pid == pid).unwrap_or(false) {
            Ok(())
        } else {
            Err(ToolError::Computer(
                "目标窗口被其它应用遮挡，无法发送真实鼠标事件".to_string(),
            ))
        }
    }

    /// `_AXUIElementGetWindow`：把 AX 窗口元素映射回 CGWindowID。
    type AxGetWindow = extern "C" fn(AXUIElementRef, *mut u32) -> i32;

    static AX_GET_WINDOW: OnceLock<Option<AxGetWindow>> = OnceLock::new();

    fn ax_window_number(element: AXUIElementRef) -> Option<i64> {
        let resolved = AX_GET_WINDOW.get_or_init(|| unsafe {
            let symbol = dlsym(
                RTLD_DEFAULT,
                b"_AXUIElementGetWindow\0".as_ptr() as *const c_char,
            );
            if symbol.is_null() {
                None
            } else {
                Some(std::mem::transmute::<*mut c_void, AxGetWindow>(symbol))
            }
        });
        let call = (*resolved)?;
        let mut window_id: u32 = 0;
        let status = unsafe { call(element, &mut window_id) };
        (status == 0 && window_id > 0).then_some(window_id as i64)
    }

    /// 按窗口号在目标进程的 AX 窗口里找回对应窗口元素。
    fn window_element(pid: i32, window_id: i64) -> Option<Owned> {
        let app = unsafe { AXUIElementCreateApplication(pid) };
        if app.is_null() {
            return None;
        }
        let app = Owned(app);
        let windows = app_windows(app.0);
        for window in windows {
            if ax_window_number(window.0) == Some(window_id) {
                return Some(window);
            }
        }
        None
    }

    fn click_at(
        x: f64,
        y: f64,
        right: bool,
        count: usize,
        pid: i32,
        window: Option<WindowRef>,
    ) -> Result<(), ToolError> {
        let (down, up, button) = if right {
            (MOUSE_RIGHT_DOWN, MOUSE_RIGHT_UP, 1u32)
        } else {
            (MOUSE_LEFT_DOWN, MOUSE_LEFT_UP, 0u32)
        };
        let point = CGPoint { x, y };
        // 跨进程鼠标事件走 HID 输入流；先确认目标窗口在该点最前面。
        let cross_process = pid != std::process::id() as i32;
        let mode = if cross_process {
            ensure_window_on_top(pid, x, y, window)?;
            PostMode::Hid
        } else {
            PostMode::Pid
        };
        // 先把整串事件建好再投递：中途失败不会留下按下的鼠标键。
        let mut events: Vec<CFTypeRef> = Vec::new();
        unsafe {
            let moved =
                make_mouse_event(MOUSE_MOVED, point, button, 0, next_event_number(), window);
            if let Some(moved) = moved {
                events.push(moved);
            }
            for step in 1..=count {
                // 同一击的 down/up 共享事件号，参考实现强调这是 AppKit
                // 把两个事件配成一次点击的依据。
                let number = next_event_number();
                for kind in [down, up] {
                    let Some(event) =
                        make_mouse_event(kind, point, button, step as i64, number, window)
                    else {
                        for created in events {
                            CFRelease(created);
                        }
                        return Err(ToolError::Computer(
                            "could not create mouse event".to_string(),
                        ));
                    };
                    events.push(event);
                }
            }
            // HID 投递前把指针挪到点击位置，结束后恢复，避免永久劫持光标。
            let restore = if mode == PostMode::Hid {
                let previous = current_pointer_location();
                CGWarpMouseCursorPosition(point);
                std::thread::sleep(std::time::Duration::from_millis(15));
                previous
            } else {
                None
            };
            for (index, event) in events.iter().enumerate() {
                post_mouse(*event, pid, mode);
                if index == 0 {
                    continue;
                }
                let is_up = (index - 1) % 2 == 1;
                if index + 1 < events.len() {
                    // 按下与抬起之间留一点时间，双击之间再隔开：与参考实现一致。
                    let millis = if is_up { 80 } else { 24 };
                    std::thread::sleep(std::time::Duration::from_millis(millis));
                }
            }
            if let Some(previous) = restore {
                CGWarpMouseCursorPosition(previous);
            }
            for event in events {
                CFRelease(event);
            }
        }
        Ok(())
    }

    struct Match<'a> {
        role: &'a str,
        title: Option<&'a str>,
        description: Option<&'a str>,
        occurrence: usize,
    }

    fn matches(element: AXUIElementRef, query: &Match) -> bool {
        if ax_string(element, "AXRole").as_deref() != Some(query.role) {
            return false;
        }
        if let Some(title) = query.title {
            if ax_string(element, "AXTitle").as_deref() != Some(title) {
                return false;
            }
        }
        if let Some(description) = query.description {
            if ax_string(element, "AXDescription").as_deref() != Some(description) {
                return false;
            }
        }
        true
    }

    fn find_element(
        element: AXUIElementRef,
        query: &Match,
        seen: &mut usize,
        budget: &mut usize,
    ) -> Option<Owned> {
        if *budget == 0 {
            return None;
        }
        *budget -= 1;
        if matches(element, query) {
            if *seen == query.occurrence {
                unsafe { core_foundation_sys::base::CFRetain(element) };
                return Some(Owned(element));
            }
            *seen += 1;
        }
        let children = ax_attr(element, "AXChildren")?;
        for child in array_items(children.0) {
            if let Some(found) = find_element(child, query, seen, budget) {
                return Some(found);
            }
        }
        None
    }

    /// 候选数量：0 表示没找到，>1 表示目标歧义。歧义不能靠"取第 0 个"消化。
    fn count_matches(element: AXUIElementRef, query: &Match, budget: &mut usize) -> usize {
        if *budget == 0 {
            return 0;
        }
        *budget -= 1;
        let mut count = usize::from(matches(element, query));
        if let Some(children) = ax_attr(element, "AXChildren") {
            for child in array_items(children.0) {
                if *budget == 0 {
                    break;
                }
                count += count_matches(child, query, budget);
            }
        }
        count
    }

    fn click(map: &Map<String, Value>) -> Result<Value, ToolError> {
        if map.contains_key("x") || map.contains_key("y") {
            let x = require_f64(map, "x")?;
            let y = require_f64(map, "y")?;
            let right = map.get("button").and_then(Value::as_str) == Some("right");
            let count = optional_i64(map, "click_count").unwrap_or(1).clamp(1, 3) as usize;
            // 显式 pid 优先；否则用窗口列表把坐标归到最前面的窗口所属进程，
            // 事件只投递给该进程，不移动用户的真实指针。
            let explicit = optional_i64(map, "pid")
                .map(|value| value as i32)
                .filter(|value| *value > 0);
            let hit = window_at(x, y);
            let pid = explicit
                .or_else(|| hit.map(|window| window.pid))
                .ok_or_else(|| {
                    ToolError::Computer(
                        "该坐标上没有可定向投递的窗口，请先调用 computer_list_windows".to_string(),
                    )
                })?;
            // 带了快照就必须是这条观察的最新代次；界面变过就拒绝，让调用方重新观察。
            let snapshot = require_fresh_snapshot(map, pid)?;
            // 目标窗口必须在当前 Space 上可见才允许 AX 命中：跨 Space 时
            // AX 命中测试会返回应用菜单栏，点下去就成了菜单操作。
            let target = explicit
                .and_then(|target_pid| window_for_pid_at(target_pid, x, y))
                .or_else(|| hit.filter(|window| window.pid == pid));
            // 坐标上的控件优先走 AXPress：后台窗口同样生效，也不产生合成事件。
            // 仅左键单击走这条路，右键与多击保留真实鼠标语义。
            if !right && count == 1 && target.is_some() {
                if let Some(element) = element_at(pid, x, y) {
                    if ax_actions(element.0)
                        .iter()
                        .any(|action| action == "AXPress")
                    {
                        let action = cf_string("AXPress");
                        let status = unsafe {
                            AXUIElementPerformAction(element.0, action.as_concrete_TypeRef())
                        };
                        if status == 0 {
                            invalidate_snapshot(pid);
                            let mut payload = Map::new();
                            payload.insert("mode".into(), json!("coordinates"));
                            payload.insert("via".into(), json!("ax-press"));
                            payload.insert("x".into(), json!(x));
                            payload.insert("y".into(), json!(y));
                            payload.insert("button".into(), json!("left"));
                            payload.insert("click_count".into(), json!(1));
                            return Ok(receipt(pid, snapshot.as_ref(), payload));
                        }
                    }
                }
            }
            click_at(x, y, right, count, pid, target)?;
            invalidate_snapshot(pid);
            let mut payload = Map::new();
            payload.insert("mode".into(), json!("coordinates"));
            payload.insert("x".into(), json!(x));
            payload.insert("y".into(), json!(y));
            payload.insert(
                "window_id".into(),
                json!(target.map(|window| window.id).unwrap_or(0)),
            );
            payload.insert("button".into(), json!(if right { "right" } else { "left" }));
            payload.insert("click_count".into(), json!(count));
            return Ok(receipt(pid, snapshot.as_ref(), payload));
        }

        let role = optional_string(map, "role").ok_or_else(|| {
            ToolError::InvalidArgument("click requires x/y or a target role".to_string())
        })?;
        let title = optional_string(map, "title");
        let description = optional_string(map, "description");
        let app = app_element(optional_pid(map))?;
        let windows = app_windows(app.0);
        if windows.is_empty() {
            return Err(ToolError::Computer("目标应用没有可操作窗口".to_string()));
        }
        let index = optional_i64(map, "window_index").unwrap_or(0).max(0) as usize;
        let window = windows.get(index.min(windows.len() - 1)).expect("window");
        let query = Match {
            role: &role,
            title: title.as_deref(),
            description: description.as_deref(),
            occurrence: optional_i64(map, "occurrence").unwrap_or(0).max(0) as usize,
        };
        let pid = pid_of(app.0)
            .ok_or_else(|| ToolError::Computer("无法读取目标应用的进程 ID".to_string()))?;
        let snapshot = require_fresh_snapshot(map, pid)?;
        // 目标歧义先行判定：多个同名控件时不能默认点第一个，那等于替用户猜。
        let mut scan_budget = 4_000usize;
        let total = count_matches(window.0, &query, &mut scan_budget);
        if total == 0 {
            return Err(ToolError::Computer(format!(
                "没有找到 role={role} 的元素；请先调用 computer_ui_tree 查看当前界面"
            )));
        }
        if total > 1 && !map.contains_key("occurrence") {
            return Err(ToolError::Computer(format!(
                "ambiguous_target: 有 {total} 个元素匹配 role={role}，请补充 title/description 或指定 occurrence 后再操作"
            )));
        }
        let mut seen = 0;
        let mut budget = 4_000usize;
        let found = find_element(window.0, &query, &mut seen, &mut budget).ok_or_else(|| {
            ToolError::Computer(format!(
                "没有找到第 {} 个 role={role} 的元素；请重新观察界面后重试",
                query.occurrence + 1
            ))
        })?;
        let actions = ax_actions(found.0);
        let element_title = ax_string(found.0, "AXTitle").unwrap_or_default();
        if actions.iter().any(|action| action == "AXPress") {
            let action = cf_string("AXPress");
            let status = unsafe { AXUIElementPerformAction(found.0, action.as_concrete_TypeRef()) };
            if status != 0 {
                // AXPress 明确失败：动作没有投递，调用方可以安全重试。
                return Err(ToolError::Computer(format!(
                    "AXPress 失败，错误码 {status}"
                )));
            }
            invalidate_snapshot(pid);
            let mut payload = Map::new();
            payload.insert("mode".into(), json!("element"));
            payload.insert("role".into(), json!(role));
            payload.insert("title".into(), json!(element_title));
            payload.insert("action".into(), json!("AXPress"));
            return Ok(receipt(pid, snapshot.as_ref(), payload));
        }
        let point = ax_point(found.0, "AXPosition");
        let size = ax_size(found.0, "AXSize");
        let (Some(point), Some(size)) = (point, size) else {
            return Err(ToolError::Computer(
                "该元素不支持 AXPress，也没有可点击的位置".to_string(),
            ));
        };
        let x = point.x + size.width / 2.0;
        let y = point.y + size.height / 2.0;
        click_at(x, y, false, 1, pid, window_for_pid_at(pid, x, y))?;
        invalidate_snapshot(pid);
        let mut payload = Map::new();
        payload.insert("mode".into(), json!("element"));
        payload.insert("role".into(), json!(role));
        payload.insert("title".into(), json!(element_title));
        payload.insert("action".into(), json!("click"));
        payload.insert("x".into(), json!(x.round()));
        payload.insert("y".into(), json!(y.round()));
        Ok(receipt(pid, snapshot.as_ref(), payload))
    }

    // ---------------------------------------------------------------- 输入

    fn type_text(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let text = map
            .get("text")
            .and_then(Value::as_str)
            .ok_or_else(|| ToolError::InvalidArgument("argument 'text' is required".to_string()))?;
        if text.is_empty() {
            return Err(ToolError::InvalidArgument(
                "text cannot be empty".to_string(),
            ));
        }
        if text.chars().count() > MAX_TEXT_CHARS {
            return Err(ToolError::InvalidArgument(format!(
                "text is longer than {MAX_TEXT_CHARS} characters"
            )));
        }
        let pid = keyboard_target()?;
        let snapshot = require_fresh_snapshot(map, pid)?;
        let replace = map.get("replace").and_then(Value::as_bool).unwrap_or(false);
        if replace {
            let system = unsafe { AXUIElementCreateSystemWide() };
            if system.is_null() {
                return Err(ToolError::Computer(
                    "could not access the focused element".to_string(),
                ));
            }
            let _system = Owned(system);
            let focused = ax_attr(system, "AXFocusedUIElement")
                .ok_or_else(|| ToolError::Computer("没有聚焦的输入控件".to_string()))?;
            let value = cf_string(text);
            let status = unsafe {
                AXUIElementSetAttributeValue(
                    focused.0,
                    cf_string("AXValue").as_concrete_TypeRef(),
                    value.as_CFTypeRef(),
                )
            };
            if status == 0 {
                invalidate_snapshot(pid);
                let mut payload = Map::new();
                payload.insert("mode".into(), json!("ax-value"));
                payload.insert("chars".into(), json!(text.chars().count()));
                return Ok(receipt(pid, snapshot.as_ref(), payload));
            }
        }
        let utf16: Vec<u16> = text.encode_utf16().collect();
        for chunk in utf16.chunks(20) {
            unsafe {
                let down = CGEventCreateKeyboardEvent(ptr::null(), 0, true);
                if down.is_null() {
                    return Err(ToolError::Computer(
                        "could not create keyboard event".to_string(),
                    ));
                }
                CGEventKeyboardSetUnicodeString(down, chunk.len(), chunk.as_ptr());
                post_to(down, pid);
                CFRelease(down);
                let up = CGEventCreateKeyboardEvent(ptr::null(), 0, false);
                if up.is_null() {
                    return Err(ToolError::Computer(
                        "could not create keyboard event".to_string(),
                    ));
                }
                CGEventKeyboardSetUnicodeString(up, chunk.len(), chunk.as_ptr());
                post_to(up, pid);
                CFRelease(up);
            }
        }
        invalidate_snapshot(pid);
        let mut payload = Map::new();
        payload.insert("mode".into(), json!("keyboard"));
        payload.insert("chars".into(), json!(text.chars().count()));
        Ok(receipt(pid, snapshot.as_ref(), payload))
    }

    fn keycode(name: &str) -> Option<(u16, u64)> {
        let name = name.to_ascii_lowercase();
        let code = match name.as_str() {
            "return" | "enter" => 36,
            "tab" => 48,
            "space" => 49,
            "delete" | "backspace" => 51,
            "escape" | "esc" => 53,
            "home" => 115,
            "end" => 119,
            "pageup" => 116,
            "pagedown" => 121,
            "forwarddelete" => 117,
            "left" => 123,
            "right" => 124,
            "down" => 125,
            "up" => 126,
            "a" => 0,
            "s" => 1,
            "d" => 2,
            "f" => 3,
            "h" => 4,
            "g" => 5,
            "z" => 6,
            "x" => 7,
            "c" => 8,
            "v" => 9,
            "b" => 11,
            "q" => 12,
            "w" => 13,
            "e" => 14,
            "r" => 15,
            "y" => 16,
            "t" => 17,
            "1" => 18,
            "2" => 19,
            "3" => 20,
            "4" => 21,
            "6" => 22,
            "5" => 23,
            "=" => 24,
            "9" => 25,
            "7" => 26,
            "-" => 27,
            "8" => 28,
            "0" => 29,
            "]" => 30,
            "o" => 31,
            "u" => 32,
            "[" => 33,
            "i" => 34,
            "p" => 35,
            "l" => 37,
            "j" => 38,
            "'" => 39,
            "k" => 40,
            ";" => 41,
            "\\" => 42,
            "," => 43,
            "/" => 44,
            "n" => 45,
            "m" => 46,
            "." => 47,
            "`" => 50,
            _ => return None,
        };
        Some((code, 0))
    }

    fn modifier(name: &str) -> Option<u64> {
        match name.to_ascii_lowercase().as_str() {
            "cmd" | "command" | "meta" => Some(FLAG_COMMAND),
            "shift" => Some(FLAG_SHIFT),
            "ctrl" | "control" => Some(FLAG_CONTROL),
            "alt" | "option" | "opt" => Some(FLAG_OPTION),
            _ => None,
        }
    }

    fn press_keys(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let keys: Vec<String> = map
            .get("keys")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(Value::as_str)
                    .map(|item| item.trim().to_ascii_lowercase())
                    .filter(|item| !item.is_empty())
                    .collect()
            })
            .unwrap_or_default();
        let (key, modifiers) = match keys.split_last() {
            Some((last, rest)) => (last.as_str(), rest),
            None => {
                return Err(ToolError::InvalidArgument(
                    "argument 'keys' must contain at least one key".to_string(),
                ))
            }
        };
        let mut flags = 0u64;
        for modifier_name in modifiers {
            flags |= modifier(modifier_name).ok_or_else(|| {
                ToolError::InvalidArgument(format!("unknown modifier '{modifier_name}'"))
            })?;
        }
        let (code, _) = keycode(key)
            .or_else(|| {
                // 单个可打印字符按其字符键位发送；其余字符用 unicode 事件。
                if key.chars().count() == 1 {
                    keycode(key)
                } else {
                    None
                }
            })
            .ok_or_else(|| ToolError::InvalidArgument(format!("unknown key '{key}'")))?;
        let pid = keyboard_target()?;
        let snapshot = require_fresh_snapshot(map, pid)?;
        unsafe {
            let down = CGEventCreateKeyboardEvent(ptr::null(), code, true);
            if down.is_null() {
                return Err(ToolError::Computer(
                    "could not create keyboard event".to_string(),
                ));
            }
            if flags != 0 {
                CGEventSetFlags(down, flags);
            }
            post_to(down, pid);
            CFRelease(down);
            let up = CGEventCreateKeyboardEvent(ptr::null(), code, false);
            if up.is_null() {
                return Err(ToolError::Computer(
                    "could not create keyboard event".to_string(),
                ));
            }
            if flags != 0 {
                CGEventSetFlags(up, flags);
            }
            post_to(up, pid);
            CFRelease(up);
        }
        invalidate_snapshot(pid);
        let mut payload = Map::new();
        payload.insert("keys".into(), json!(keys));
        payload.insert("flags".into(), json!(flags));
        Ok(receipt(pid, snapshot.as_ref(), payload))
    }

    fn scroll(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let dy = optional_i64(map, "dy").unwrap_or(0).clamp(-200, 200) as i32;
        let dx = optional_i64(map, "dx").unwrap_or(0).clamp(-200, 200) as i32;
        if dy == 0 && dx == 0 {
            return Err(ToolError::InvalidArgument(
                "dx or dy must be non-zero".to_string(),
            ));
        }
        let x = map.get("x").and_then(Value::as_f64);
        let y = map.get("y").and_then(Value::as_f64);
        let pid = optional_i64(map, "pid")
            .map(|value| value as i32)
            .filter(|value| *value > 0)
            .or_else(|| match (x, y) {
                (Some(x), Some(y)) => pid_at(x, y),
                _ => None,
            })
            .map(Ok)
            .unwrap_or_else(keyboard_target)?;
        let snapshot = require_fresh_snapshot(map, pid)?;
        let window = match (x, y) {
            (Some(px), Some(py)) => window_for_pid_at(pid, px, py)
                .or_else(|| window_at(px, py).filter(|window| window.pid == pid)),
            _ => None,
        };
        // 跨进程滚轮与点击同理：postToPid 的鼠标类事件会被系统丢弃，
        // 有坐标时改走 HID 并在结束后恢复指针。
        let mut restore: Option<CGPoint> = None;
        let mut mode = PostMode::Pid;
        if pid != std::process::id() as i32 {
            if let (Some(px), Some(py)) = (x, y) {
                ensure_window_on_top(pid, px, py, window)?;
                restore = current_pointer_location();
                unsafe { CGWarpMouseCursorPosition(CGPoint { x: px, y: py }) };
                std::thread::sleep(std::time::Duration::from_millis(15));
                mode = PostMode::Hid;
            }
        }
        unsafe {
            let event = CGEventCreateScrollWheelEvent2(ptr::null(), 1, 2, dy, dx, 0);
            if event.is_null() {
                if let Some(previous) = restore {
                    CGWarpMouseCursorPosition(previous);
                }
                return Err(ToolError::Computer(
                    "could not create scroll event".to_string(),
                ));
            }
            if let (Some(px), Some(py)) = (x, y) {
                CGEventSetLocation(event, CGPoint { x: px, y: py });
                if let Some(window) = window {
                    // 滚轮也要声明窗口，CEF 应用才认这是发给它的输入。
                    CGEventSetIntegerValueField(event, SCROLL_WINDOW_NUMBER, window.id);
                    CGEventSetIntegerValueField(event, WINDOW_UNDER_POINTER, window.id);
                    CGEventSetIntegerValueField(event, WINDOW_UNDER_POINTER_CAN_HANDLE, window.id);
                    set_window_location(
                        event,
                        CGPoint {
                            x: px - window.x,
                            y: py - window.y,
                        },
                    );
                }
            }
            post_mouse(event, pid, mode);
            CFRelease(event);
            if let Some(previous) = restore {
                CGWarpMouseCursorPosition(previous);
            }
        }
        invalidate_snapshot(pid);
        let mut payload = Map::new();
        payload.insert("dx".into(), json!(dx));
        payload.insert("dy".into(), json!(dy));
        payload.insert(
            "window_id".into(),
            json!(window.map(|w| w.id).unwrap_or(0)),
        );
        Ok(receipt(pid, snapshot.as_ref(), payload))
    }

    fn focus_app(map: &Map<String, Value>) -> Result<Value, ToolError> {
        let app = app_element(optional_pid(map))?;
        let status = unsafe {
            AXUIElementSetAttributeValue(
                app.0,
                cf_string("AXFrontmost").as_concrete_TypeRef(),
                CFBoolean::true_value().as_CFTypeRef(),
            )
        };
        if status != 0 {
            return Err(ToolError::Computer(format!(
                "无法将目标应用切到前台，错误码 {status}"
            )));
        }
        Ok(json!({"pid": pid_of(app.0), "frontmost": true}))
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn parses_keys_and_modifiers() {
            assert_eq!(modifier("cmd"), Some(FLAG_COMMAND));
            assert_eq!(modifier("shift"), Some(FLAG_SHIFT));
            assert_eq!(modifier("unknown"), None);
            assert_eq!(keycode("return").map(|(code, _)| code), Some(36));
            assert_eq!(keycode("T").map(|(code, _)| code), Some(17));
        }

        #[test]
        fn a_queued_action_is_dropped_when_the_session_is_cancelled() {
            use super::super::{acquire_session, cancel_pending};

            let held = acquire_session().expect("first slot");
            let waiter = std::thread::spawn(|| {
                acquire_session()
                    .map(|_| ())
                    .map_err(|error| error.to_string())
            });
            // 让等待线程先进入队列，再取消它。
            std::thread::sleep(std::time::Duration::from_millis(50));
            cancel_pending();
            let outcome = waiter.join().expect("waiter thread");
            assert!(outcome.is_err());
            assert!(outcome.unwrap_err().contains("cancelled"));

            drop(held);
            // 取消只作废旧队列：取消之后新到达的动作属于新的一次运行，照常执行。
            assert!(acquire_session().is_ok());
        }

        #[test]
        fn a_snapshot_is_only_valid_for_the_observation_that_produced_it() {
            // 独立 pid，避免并行测试共享快照表时互相覆盖。
            let snapshot = issue_snapshot(4242);
            let mut map = Map::new();
            map.insert("snapshot_id".into(), json!(snapshot.id));
            assert!(require_fresh_snapshot(&map, 4242).is_ok());
            // 动作一旦投递，这条观察就作废：必须重新观察才能再次操作。
            invalidate_snapshot(4242);
            let error = require_fresh_snapshot(&map, 4242).unwrap_err();
            assert!(error.to_string().contains("stale_target"));
        }

        #[test]
        fn a_snapshot_from_another_process_is_stale() {
            let snapshot = issue_snapshot(5001);
            let mut map = Map::new();
            map.insert("snapshot_id".into(), json!(snapshot.id));
            assert!(require_fresh_snapshot(&map, 5002).is_err());
        }

        #[test]
        fn an_action_without_a_snapshot_stays_compatible() {
            let map = Map::new();
            assert!(require_fresh_snapshot(&map, 6001).unwrap().is_none());
        }

        #[test]
        fn lists_on_screen_windows() {
            // 不依赖辅助功能权限：窗口枚举在未授权时也应返回结构而不是崩溃。
            let value = execute(COMPUTER_LIST_WINDOWS, &json!({"limit": 5})).unwrap();
            assert!(value["windows"].is_array());
            assert!(value["count"].as_u64().unwrap_or(0) <= 5);
        }
    }
}
