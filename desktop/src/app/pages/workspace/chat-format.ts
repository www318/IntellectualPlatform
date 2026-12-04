/** 对话面板共用的体积/时间格式化；字节与字符分开，避免单位互相冒充。 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** 用户消息的一个渲染块：普通段落，或围栏代码块。 */
export type UserMessageBlock =
  | { kind: "text"; text: string }
  | { kind: "code"; lang: string; text: string };

const FENCE = /^```(.*)$/;

/**
 * 把用户输入切成「段落 / 围栏代码块」。
 *
 * 只认行首三反引号，不做完整 Markdown：用户消息是输入原文，不该被渲染成
 * 富文本；但粘贴的日志与代码需要等宽显示，所以围栏要单独成块。
 * 未闭合的围栏按「直到末尾都是代码」处理——截断粘贴时这比丢内容更可靠。
 */
export function splitUserMessage(source: string): UserMessageBlock[] {
  const lines = source.split("\n");
  const blocks: UserMessageBlock[] = [];
  let text: string[] = [];

  const flushText = () => {
    const raw = text.join("\n");
    text = [];
    for (const chunk of raw.split(/\n{2,}/)) {
      const trimmed = chunk.replace(/^\n+|\n+$/g, "");
      if (trimmed.trim()) blocks.push({ kind: "text", text: trimmed });
    }
  };

  for (let index = 0; index < lines.length; index += 1) {
    const fence = FENCE.exec(lines[index]);
    if (!fence) {
      text.push(lines[index]);
      continue;
    }
    flushText();
    const lang = fence[1].trim().split(/\s+/)[0] ?? "";
    const body: string[] = [];
    index += 1;
    while (index < lines.length && !FENCE.test(lines[index])) {
      body.push(lines[index]);
      index += 1;
    }
    // 未闭合时 index 已到末尾；闭合时跳过结束标记所在行。
    if (index < lines.length) index += 1;
    blocks.push({ kind: "code", lang, text: body.join("\n") });
    index -= 1;
  }

  flushText();
  return blocks;
}

/** 折叠阈值：超过这个行数的消息默认收起，避免一条长粘贴把对话顶走。 */
export const MESSAGE_COLLAPSE_LINES = 12;

/** 消息折算行数：代码块按自身行数计，段落按换行计。 */
export function userMessageLineCount(source: string): number {
  return source.split("\n").length;
}
