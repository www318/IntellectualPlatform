/** 把任意异常收敛成可展示的一行文本；调用方不需要区分 Error 与字符串。 */
export function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}
