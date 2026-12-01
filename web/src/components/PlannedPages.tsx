import {
  BoundaryNote,
  CapabilityBadge,
  PageHeader,
  Section,
} from "./ui";

function PlannedShell({
  title,
  subtitle,
  requires,
  available,
  children,
}: {
  title: string;
  subtitle: string;
  requires: string[];
  available: string;
  children?: React.ReactNode;
}) {
  return (
    <>
      <PageHeader
        title={title}
        subtitle={subtitle}
        badge={<CapabilityBadge state="planned" detail="当前不可用，仅说明规划与依赖" />}
      />
      <BoundaryNote title="当前不可用">
        该能力尚未提供后端路由、数据结构或界面。本页只说明规划边界，不包含可提交、可保存或可执行的操作。
      </BoundaryNote>
      <Section title="依赖条件">
        <ul className="ipx-list">
          {requires.map((item) => <li key={item}>{item}</li>)}
        </ul>
      </Section>
      <Section title="当前可用的替代能力">
        <p className="ipx-muted">{available}</p>
      </Section>
      {children}
    </>
  );
}

export function KnowledgeGraphPlan({ onNavigate }: { onNavigate: (view: string) => void }) {
  return (
    <PlannedShell
      title="知识图谱"
      subtitle="企业级实体、关系与血缘的查询和治理。"
      requires={[
        "统一的实体与关系数据契约（跨文档、数据源与上下文）",
        "实体消歧、别名与合并的治理规则",
        "图谱查询 API 与增量构建任务",
        "节点/边权限继承与审计",
      ]}
      available="文档级关系图已在「知识库」的文档详情中提供，可查看文档之间的引用关系；企业级图谱查询与可视化尚未提供。"
    >
      <Section title="已有入口">
        <button className="ipx-button" type="button" onClick={() => onNavigate("workspace")}>打开知识库</button>
      </Section>
    </PlannedShell>
  );
}

export function A2APlan({ onNavigate }: { onNavigate: (view: string) => void }) {
  return (
    <PlannedShell
      title="A2A"
      subtitle="Agent 之间的标准协议发现、委派与结果交换。"
      requires={[
        "Agent Card 与能力发现的数据结构",
        "跨租户/跨组织的身份与信任模型",
        "任务委派、超时、重试与幂等语义",
        "A2A 端点、审计与配额",
      ]}
      available="当前多 Agent 协作通过「Agent 团队」与「协作运行」在租户内完成；跨组织 A2A 协议尚未接入。"
    >
      <Section title="已有入口">
        <button className="ipx-button" type="button" onClick={() => onNavigate("teams")}>打开 Agent 团队</button>
      </Section>
    </PlannedShell>
  );
}

export function ExperimentsPlan({ onNavigate }: { onNavigate: (view: string) => void }) {
  return (
    <PlannedShell
      title="实验"
      subtitle="评估集、基线、实验对比与回放。"
      requires={[
        "评估结果的持久化模型（样本、指标、阈值版本）",
        "评估集与基线管理界面",
        "实验对比与回放的数据契约",
        "与 CI / 发布门禁的关联",
      ]}
      available="「评估」页可以执行一次无状态评估并查看指标与阈值失败原因，但结果不会保存，也无法创建实验或对比历史基线。"
    >
      <Section title="已有入口">
        <button className="ipx-button" type="button" onClick={() => onNavigate("evaluations")}>打开评估</button>
      </Section>
    </PlannedShell>
  );
}
