const VERIFICATION_SUMMARY_LABEL: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  mixed: "部分通过",
  not_run: "未运行",
};

export function verificationSummaryLabel(summary: string): string {
  return VERIFICATION_SUMMARY_LABEL[summary] ?? summary;
}
