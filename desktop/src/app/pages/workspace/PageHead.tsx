import { PageHead as PageHeadView } from "../../ui";

export function PageHead({ native }: { native: boolean }) {
  return (
    <PageHeadView
      title="工作空间"
      description="Monaco 编辑、Diff 与 Git 变更；写入只由你的显式操作触发。"
      actions={
        <span className={`chip${native ? " ok" : " warn"}`}>
          {native ? "本机命令可用" : "需要桌面端"}
        </span>
      }
    />
  );
}
