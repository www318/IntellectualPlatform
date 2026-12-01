//! IM 文本命令解析。纯函数，平台侧只负责把一行文本递进来。

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ImCommand {
    Help,
    Status,
    New(Option<String>),
    Sessions(Option<String>),
    Resume(String),
    Projects(Option<String>),
    Stop,
    Clear,
    Cancel,
    Approve(String),
    Reject(String),
    Unknown(String),
    Chat(String),
}

pub fn parse_command(text: &str) -> ImCommand {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return ImCommand::Chat(String::new());
    }
    let (head, rest) = match trimmed.split_once(char::is_whitespace) {
        Some((head, rest)) => (head, rest.trim()),
        None => (trimmed, ""),
    };
    let lower = head.to_ascii_lowercase();
    match lower.as_str() {
        "/help" | "/start" | "帮助" | "菜单" => ImCommand::Help,
        "/status" | "状态" => ImCommand::Status,
        "/new" | "新会话" => ImCommand::New(optional(rest)),
        "/sessions" | "会话列表" => ImCommand::Sessions(optional(rest)),
        "/resume" | "继续" => {
            if rest.is_empty() {
                ImCommand::Sessions(None)
            } else {
                ImCommand::Resume(rest.to_string())
            }
        }
        "/projects" | "项目列表" => ImCommand::Projects(optional(rest)),
        "/stop" | "停止" => ImCommand::Stop,
        "/clear" | "清空" => ImCommand::Clear,
        "/cancel" | "取消" => ImCommand::Cancel,
        "/approve" | "批准" => ImCommand::Approve(rest.to_string()),
        "/reject" | "拒绝" => ImCommand::Reject(rest.to_string()),
        _ if head.starts_with('/') => ImCommand::Unknown(head.to_string()),
        _ => ImCommand::Chat(trimmed.to_string()),
    }
}

fn optional(value: &str) -> Option<String> {
    if value.is_empty() {
        None
    } else {
        Some(value.to_string())
    }
}

pub fn help_text() -> String {
    [
        "IPX IM 遥控命令：",
        "/help — 查看命令",
        "/status — 当前会话、运行状态",
        "/new [编号或路径] — 开一条新会话",
        "/sessions [项目] — 查看历史会话",
        "/resume <编号> — 继续某条会话",
        "/projects [编号] — 列出/切换知识库",
        "/clear — 清空上下文，保留知识库",
        "/stop — 停止本轮运行",
        "/cancel — 退出选择",
        "直接发文字就是向 IPX Agent 提问。",
    ]
    .join("\n")
}

pub fn usage_text() -> String {
    "直接发一句话就是向 Agent 提问；发 /help 查看命令。".to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slash_commands_are_recognized() {
        assert_eq!(parse_command("/help"), ImCommand::Help);
        assert_eq!(parse_command("/status"), ImCommand::Status);
        assert_eq!(parse_command("/new"), ImCommand::New(None));
        assert_eq!(parse_command("/new 2"), ImCommand::New(Some("2".into())));
        assert_eq!(
            parse_command("/sessions projects"),
            ImCommand::Sessions(Some("projects".into()))
        );
        assert_eq!(parse_command("/resume 3"), ImCommand::Resume("3".into()));
        assert_eq!(parse_command("/stop"), ImCommand::Stop);
    }

    #[test]
    fn chinese_aliases_work() {
        assert_eq!(parse_command("帮助"), ImCommand::Help);
        assert_eq!(parse_command("停止"), ImCommand::Stop);
        assert_eq!(parse_command("继续 2"), ImCommand::Resume("2".into()));
    }

    #[test]
    fn plain_text_stays_chat_and_unknown_commands_do_not_reach_the_agent() {
        assert_eq!(
            parse_command("帮我看下合同风险"),
            ImCommand::Chat("帮我看下合同风险".into())
        );
        assert_eq!(parse_command("/wat"), ImCommand::Unknown("/wat".into()));
    }
}
