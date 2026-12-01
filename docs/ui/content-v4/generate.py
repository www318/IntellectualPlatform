"""AI-first IPX content concepts. Navigation is clipped and remains unchanged."""

from __future__ import annotations

import importlib.util
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).parent
SOURCE = ROOT.parent / "design-v2" / "generate.py"
module_spec = importlib.util.spec_from_file_location("ipx_ui_base", SOURCE)
assert module_spec and module_spec.loader
base = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(base)


def title(d: base.Drawing, x: int, y: int, value: str, detail: str = "") -> None:
    d.text(x, y, value, 18, "#14243B", 700)
    if detail:
        d.text(x, y + 24, detail, 11, "#7B8BA1")


def search(d: base.Drawing, x: int, y: int, w: int, hint: str) -> None:
    d.rect(x, y, w, 38, "#fff", "#CAD6E5", 6)
    d.text(x + 15, y + 25, f"⌕  {hint}", 12, "#8B9AAC")


def row(d: base.Drawing, x: int, y: int, w: int, name: str, detail: str, state: str = "", action: str = "查看") -> None:
    d.rect(x, y, w, 72, "#fff", "#E3EAF2", 6)
    d.text(x + 17, y + 28, name, 13, "#253348", 650)
    d.text(x + 17, y + 52, detail, 11, "#7A899E")
    if state:
        kind = "green" if state in ("正常", "已完成", "已发布", "可用", "在线") else "orange" if state in ("运行中", "待审批", "待确认", "同步中") else "red"
        d.pill(x + w - 195, y + 40, state, kind)
    d.text(x + w - 69, y + 40, f"{action} →", 11, "#2563EB", 600)


def insight(d: base.Drawing, x: int, y: int, w: int, heading: str, body: str, action: str = "查看依据") -> None:
    d.rect(x, y, w, 88, "#EFF5FF", "#CADCFF", 8)
    d.rect(x + 16, y + 19, 30, 30, "#2563EB", radius=8)
    d.text(x + 24, y + 40, "✦", 14, "#fff", 700)
    d.text(x + 58, y + 31, heading, 13, "#1D4ED8", 700)
    d.text(x + 58, y + 55, body, 12, "#49627F")
    d.text(x + w - 87, y + 55, f"{action} →", 11, "#2563EB", 600)


def panel(d: base.Drawing, x: int, y: int, w: int, h: int, heading: str, detail: str = "") -> None:
    d.card(x, y, w, h)
    title(d, x + 22, y + 36, heading, detail)
    d.line(x, y + (75 if detail else 56), x + w, y + (75 if detail else 56))


def home(d: base.Drawing) -> None:
    insight(d, 280, 185, 1287, "今日工作摘要", "3 个任务正在运行，2 项高风险操作等待审批；知识索引健康。", "处理事项")
    panel(d, 280, 293, 810, 270, "发起 AI 任务", "明确任务目标，系统自动匹配 Agent；提交后可追踪工具调用与引用。")
    d.rect(302, 389, 766, 90, "#fff", "#C4D2E4", 7)
    d.text(321, 423, "输入业务目标，例如：汇总本周销售变化并生成可引用的报告…", 13, "#94A3B8")
    d.text(303, 533, "知识范围：企业知识库  ▾", 12, "#5B6D84")
    d.text(565, 533, "执行者：自动选择  ▾", 12, "#5B6D84")
    d.button(938, 507, "开始执行", True, 130)
    panel(d, 1110, 293, 457, 270, "待处理", "需要你决定的审批与异常")
    row(d, 1128, 382, 421, "发送客户合同", "张华 · 高风险工具", "待审批", "审批")
    row(d, 1128, 464, 421, "产品索引失败", "数据源：销售政策目录", "异常", "修复")
    panel(d, 280, 583, 810, 312, "最近任务", "从运行中任务继续处理，或查看已完成交付。")
    for i, item in enumerate([("Q4 销售分析报告", "运营分析 Agent · 4 / 6 步", "运行中"),
                              ("合同付款条款核查", "合规审查助手 · 引用 3 处", "已完成"),
                              ("客户方案材料整理", "市场资料助手 · 等待确认", "待审批")]):
        row(d, 301, 672 + i * 76, 768, *item)
    panel(d, 1110, 583, 457, 312, "知识与能力", "进入常用资源")
    for i, item in enumerate([("12 个知识库", "1,251 份文档可检索"), ("8 位数字员工", "7 位可派任务"), ("14 个工作流", "4 个正在执行")]):
        row(d, 1128, 672 + i * 72, 421, *item, action="进入")


def chat(d: base.Drawing) -> None:
    panel(d, 280, 185, 875, 710, "政策查询 · 当前对话", "知识范围：产品与销售政策    执行者：知识助手    引用已启用")
    d.rect(567, 287, 558, 64, "#EAF1FF", radius=9)
    d.text(584, 325, "7 月燃油赛道的个贷和置换政策有哪些变化？", 13, "#2B4670")
    d.rect(301, 379, 822, 293, "#F8FAFD", "#E2EAF4", 8)
    d.text(322, 412, "知识助手  ·  已完成", 13, "#2563EB", 700)
    for i, value in enumerate(["个贷：农行“5 免 3”产品有效期延长至 2026 年末。", "零 / 低首付专项产品新增平安租赁方案。", "置换：瑞虎 8 新版型名称调整，艾瑞泽 8 征服版额度变化。"]):
        d.text(322, 455 + i * 38, value, 13, "#334155")
    d.rect(322, 581, 778, 50, "#EAF1FF", radius=6)
    d.text(338, 610, "[1] 7 月燃油赛道政策支持.pdf · 第 1、12 页   打开原文 ↗", 12, "#1D4ED8", 600)
    d.rect(302, 731, 821, 106, "#fff", "#C4D2E4", 7)
    d.text(320, 764, "继续提问；Ctrl / ⌘ + Enter 发送", 13, "#94A3B8")
    d.text(320, 867, "本次对话使用当前身份与知识权限", 11, "#8B9AAC")
    d.button(984, 847, "发送", True, 137)
    panel(d, 1175, 185, 392, 364, "任务过程", "每一步可追踪，并保留失败原因。")
    for i, (name, state) in enumerate([("理解问题", "已完成"), ("检索授权文档", "已完成"), ("生成并核对引用", "已完成")]):
        row(d, 1193, 278 + i * 81, 356, name, "可查看详情与耗时", state, "详情")
    panel(d, 1175, 567, 392, 328, "来源与证据", "回答仅引用当前有权访问的文档。")
    row(d, 1193, 658, 356, "燃油赛道政策支持.pdf", "第 1 页 · 核心变化", action="原文")
    row(d, 1193, 740, 356, "燃油赛道政策支持.pdf", "第 12 页 · 置换政策表", action="原文")


DIRECTORIES = {
    "employees": ("数字员工目录", "按职责与授权查找执行者；选择后直接派发任务。", "搜索员工、职责或工具", [
        ("知识助手", "政策问答 · 知识检索 / 引用核验", "可用"), ("销售分析 Agent", "销售数据汇总 · CRM / 表格", "运行中"),
        ("合同审阅助手", "合同条款风险审查 · 文档 / 审批", "可用"), ("市场资料助手", "产品材料与竞品分析 · 文档 / 搜索", "可用")],
        "选中员工", ["职责：政策问答", "授权工具：4 个", "最近运行：今天 11:20", "派发任务 →"]),
    "teams": ("团队目录", "选择协作团队，查看成员分工与交付能力。", "搜索团队或成员", [
        ("市场研究团队", "市场主管 + 4 位成员", "可用"), ("运营分析团队", "数据主管 + 5 位成员", "运行中"),
        ("合规审查团队", "合规主管 + 3 位成员", "可用"), ("客户响应团队", "客户经理 + 3 位成员", "可用")],
        "团队任务", ["团队：市场研究团队", "目标：生成竞品报告", "知识范围：市场资料", "启动协作 →"]),
    "skills": ("技能目录", "查看适用范围、版本和执行效果。", "搜索技能或触发词", [
        ("政策问答规范", "企业级 · 引用核验 · v3", "已发布"), ("合同风险检查", "法务部 · 审批策略 · v2", "已发布"),
        ("销售数据分析", "销售 Agent · 报表工具 · v5", "已发布"), ("客户摘要模板", "客户团队 · 待审候选", "待确认")],
        "技能建议", ["从成功任务提炼候选技能", "需审核后才可发布", "版本可回滚", "查看候选 →"]),
    "market": ("MCP 工具目录", "发现与绑定工具；高风险操作先审批。", "搜索工具、端点或能力", [
        ("knowledge_search", "IPX 内置 · 企业知识检索", "正常"), ("crm_customer_lookup", "CRM Server · 客户查询 · 高风险", "正常"),
        ("send_contract", "法务 MCP · 合同发送 · 高风险", "正常"), ("erp_order_query", "ERP Server · 订单查询", "异常")],
        "工具详情", ["输入 Schema 已验证", "Agent 授权：3 个", "风险等级：高", "绑定或测试 →"]),
    "devices": ("本地设备目录", "按设备授权只读能力，查看连接和调用记录。", "搜索设备或所有者", [
        ("张华的 MacBook", "张华 · 文件读取 / 目录浏览", "在线"), ("财务分析工作站", "李明 · 文件读取", "在线"),
        ("研发测试机", "王宁 · 目录浏览", "离线"), ("历史笔记本", "赵敏 · 已吊销", "异常")],
        "设备权限", ["令牌仅配对时显示", "授权能力：2 项", "最近连接：今天 11:33", "查看调用日志 →"]),
    "integrations": ("集成目录", "管理消息入口、模型服务与企业业务系统。", "搜索集成名称", [
        ("飞书企业应用", "消息、审批与通知", "正常"), ("模型网关", "模型路由、配额与成本", "正常"),
        ("CRM 系统", "客户资料与工具调用", "正常"), ("ERP 系统", "订单查询与数据同步", "异常")],
        "连接状态", ["最近探测：今天 11:40", "Webhook 验签：已启用", "凭证：服务端管理", "查看事件日志 →"]),
}


def directory(d: base.Drawing, key: str) -> None:
    heading, detail, hint, items, side, facts = DIRECTORIES[key]
    insight(d, 280, 185, 1287, "智能推荐", f"根据当前任务和权限，为你推荐合适的{heading.replace('目录', '')}。", "查看规则")
    panel(d, 280, 293, 860, 602, heading, detail)
    search(d, 301, 389, 815, hint)
    d.text(302, 452, "全部    可用    运行中    需处理", 12, "#64748B", 600)
    for i, (name, desc, state) in enumerate(items):
        row(d, 301, 479 + i * 90, 815, name, desc, state, "选择")
    panel(d, 1160, 293, 407, 602, side, "先查看能力与边界，再启动操作。")
    for i, fact in enumerate(facts):
        d.rect(1181, 388 + i * 91, 365, 66, "#F8FAFD", "#E4EAF2", 6)
        d.text(1198, 428 + i * 91, fact, 13, "#334155", 600)


def process(d: base.Drawing, key: str) -> None:
    cfg = {
        "collaborations": ("协作运行看板", "从拆解到交付，一眼确认每个 Agent 的责任与进度。", ["目标拆解", "并行采集", "交叉核验", "汇总交付"], "2026 市场竞品调研"),
        "datasources": ("同步与索引流水线", "来源状态、处理进度、失败节点和重试动作集中在一处。", ["连接数据源", "增量同步", "解析与切分", "向量 / 全文索引"], "销售政策目录"),
        "workflows": ("工作流画布", "从 Agent、MCP 工具和人工审批节点构建可恢复的流程。", ["触发任务", "Agent 分析", "人工审批", "生成产物"], "合同审核与归档"),
    }[key]
    heading, detail, stages, selected = cfg
    panel(d, 280, 185, 1287, 74, heading, detail)
    panel(d, 280, 278, 860, 617, "执行链路", f"当前选择：{selected}    ·    版本与运行记录可追溯")
    for i, stage in enumerate(stages):
        x = 311 + (i % 2) * 366
        y = 393 + (i // 2) * 196
        d.card(x, y, 315, 118)
        d.rect(x, y, 5, 118, "#2563EB" if i < 2 else "#91B2F2", radius=2)
        d.text(x + 21, y + 39, f"0{i+1}   {stage}", 16, "#20324C", 700)
        d.text(x + 21, y + 69, "已记录输入、输出与执行耗时", 11, "#7B8BA1")
        d.pill(x + 22, y + 96, "已完成" if i < 2 else "待执行", "green" if i < 2 else "orange")
    for x1, y1, x2, y2 in [(626, 450, 677, 450), (834, 511, 834, 589), (677, 646, 626, 646)]:
        d.line(x1, y1, x2, y2, "#91ADD8")
    panel(d, 1160, 278, 407, 617, "节点详情", "选中步骤后可查看参数、结果和失败原因。")
    for i, label in enumerate(["状态  已完成", "执行者  数据分析 Agent", "耗时  1.8 秒", "来源与引用  3 处", "异常策略  自动重试"]):
        d.rect(1181, 375 + i * 80, 365, 58, "#F8FAFD", "#E4EAF2", 5)
        d.text(1198, 411 + i * 80, label, 12, "#334155")
    d.button(1402, 823, "查看运行", True, 140)


def knowledge(d: base.Drawing) -> None:
    panel(d, 280, 185, 1287, 121, "企业知识检索", "按身份与文档 ACL 检索，结果显示命中段落、版本和页码。")
    search(d, 302, 251, 1080, "搜索制度、产品政策、合同或问题…")
    d.button(1401, 251, "搜索", True, 144)
    panel(d, 280, 326, 859, 569, "检索结果", "混合检索 · 语义 + 关键词    筛选：全部知识库")
    for i, (name, excerpt, source) in enumerate([
        ("2026 年 7 月燃油赛道政策支持", "农行“5 免 3”产品有效期延长至 12 月 31 日…", "PDF · 第 1 页 · 销售部可见"),
        ("销售政策执行说明", "对零 / 低首付客户的适用条件和禁止行为…", "DOCX · 第 4 节 · 销售部可见"),
        ("置换政策汇总表", "艾瑞泽 8 征服版分版型列明置换金额…", "XLSX · 工作表 2 · 销售部可见")]):
        y = 425 + i * 149
        d.card(301, y, 817, 129)
        d.text(318, y + 31, name, 15, "#1D4ED8", 700)
        d.text(318, y + 63, excerpt, 12, "#475569")
        d.text(318, y + 100, source, 11, "#7B8BA1")
        d.text(987, y + 100, "打开原文 ↗", 11, "#2563EB", 600)
    panel(d, 1159, 326, 408, 569, "AI 综合回答", "只有引用可核验时才展示结论。")
    d.text(1183, 426, "核心变化", 15, "#1D4ED8", 700)
    for i, line in enumerate(["1. 个贷产品有效期调整", "2. 低首付产品范围变化", "3. 部分车型置换额度调整"]):
        d.text(1183, 469 + i * 40, line, 12, "#334155")
    d.rect(1181, 624, 365, 67, "#EAF1FF", radius=6)
    d.text(1195, 653, "引用 3 处 · 点击可跳原文", 12, "#1D4ED8")
    d.button(1182, 743, "继续在 AI 对话中追问", True, 231)


def files(d: base.Drawing, key: str) -> None:
    is_artifact = key == "artifacts"
    panel(d, 280, 185, 1287, 74, "交付产物" if is_artifact else "Agent 工作区", "从任务追溯生成文件与访问边界。" if is_artifact else "查看受控文件树、执行上下文和最近操作。")
    panel(d, 280, 278, 330, 617, "目录", "按任务与项目组织")
    for i, value in enumerate((["全部产物", "报告", "演示文稿", "表格", "代码"] if is_artifact else ["销售分析", "研发代码", "合同审阅", "市场研究", "共享资源"])):
        y = 387 + i * 71
        d.rect(297, y, 296, 48, "#EAF1FF" if i == 0 else "#fff", radius=6)
        d.text(315, y + 30, f"▣  {value}", 13, "#1D4ED8" if i == 0 else "#475569", 600)
    panel(d, 629, 278, 615, 617, "最近文件", "名称、来源、权限与更新时间")
    names = ["Q4 销售分析报告.pdf", "客户方案介绍.pptx", "合同风险清单.xlsx", "产品文档摘要.docx"] if is_artifact else ["sales-q4.csv", "analysis.py", "notes.md", "report-draft.docx"]
    for i, name in enumerate(names):
        row(d, 649, 391 + i * 89, 575, name, "来源：经营数据汇总 · 今天 11:42" if i == 0 else "已授权 · 昨天更新", action="预览")
    panel(d, 1263, 278, 304, 617, "预览与权限", "选中文件后展示详情。")
    d.rect(1282, 382, 266, 189, "#F3F6FA", "#E3EAF2", 6)
    d.text(1332, 483, "文件内容预览", 16, "#94A3B8")
    for i, item in enumerate(["所有者：当前团队", "可见范围：已授权成员", "引用：关联原任务", "版本：v2"]):
        d.text(1283, 618 + i * 43, item, 12, "#475569")
    d.button(1282, 813, "查看完整详情", True, 266)


def ledger(d: base.Drawing, key: str) -> None:
    data = {
        "memory": ("长期记忆", "仅保留有来源、作用域和有效期的事实。", ["回答必须标注原文出处", "销售报表按季度汇总", "合同金额超限需审批", "客户简称规范"], "事实详情", ["来源：管理员配置", "作用域：全企业", "有效期：长期", "冲突检查：通过"]),
        "approvals": ("待我审批", "逐项核对操作者、工具、参数和期限。", ["发送客户合同", "导出客户资料", "共享项目文档", "变更合同模板"], "审批快照", ["工具：send_contract", "申请人：张华", "参数摘要：合同.pdf", "到期：今天 18:00"]),
    }[key]
    heading, detail, names, side, facts = data
    insight(d, 280, 185, 1287, "安全提示", "决策前请查看操作快照、权限范围与原始依据。", "查看规则")
    panel(d, 280, 293, 850, 602, heading, detail)
    d.text(302, 402, "全部       待处理       已通过       已拒绝", 12, "#64748B", 600)
    for i, name in enumerate(names):
        row(d, 301, 445 + i * 96, 807, name, "申请人：张华 · 今天 11:18" if key == "approvals" else "来源可追溯 · 最近核验 2 天前", "待审批" if key == "approvals" and i < 2 else "正常", "核对")
    panel(d, 1150, 293, 417, 602, side, "已保存的内容不可在审批后更改。" if key == "approvals" else "事实可编辑、撤销与审计。")
    for i, fact in enumerate(facts):
        d.text(1172, 402 + i * 58, fact, 12, "#334155", 600)
        d.line(1172, 419 + i * 58, 1544, 419 + i * 58)
    if key == "approvals":
        d.button(1172, 748, "拒绝", False, 169)
        d.button(1353, 748, "批准", True, 169)
    else:
        d.button(1172, 748, "查看引用来源", True, 211)


def monitor(d: base.Drawing) -> None:
    base.metrics(d, [("今日任务", "1,284", "次"), ("成功率", "98.4%", "近 24 小时"), ("平均耗时", "2.8 秒", "响应"), ("待处理告警", "2", "项")])
    panel(d, 280, 309, 830, 303, "运行趋势", "任务成功、失败与平均耗时 · 近 7 天")
    for i, h in enumerate([82, 123, 106, 142, 126, 176, 154]):
        x = 322 + i * 106
        d.rect(x, 554 - h, 33, h, "#78A5F5", radius=4)
        d.rect(x + 37, 554 - int(h * .31), 13, int(h * .31), "#E6A3A0", radius=3)
        d.text(x + 2, 583, f"11/{24+i}", 11, "#94A3B8")
    panel(d, 1130, 309, 437, 303, "智能异常摘要", "自动聚合值得处理的变化")
    row(d, 1149, 401, 399, "ERP MCP 延迟升高", "持续 12 分钟 · 高优先级", "异常", "定位")
    row(d, 1149, 484, 399, "文档索引失败 3 次", "数据源：销售政策目录", "异常", "修复")
    panel(d, 280, 632, 1287, 263, "服务健康", "点击服务查看调用链、错误分布与最近部署。")
    for i, (name, latency, state) in enumerate([("API / 身份服务", "82 ms", "正常"), ("检索 API", "146 ms", "正常"), ("Agent Runtime", "2.8 s", "正常"), ("ERP MCP Server", "1.9 s", "异常")]):
        x = 300 + i * 311
        d.card(x, 728, 292, 131)
        d.text(x + 16, 760, name, 13, "#334155", 650)
        d.text(x + 16, 794, latency, 18, "#14243B", 700)
        d.pill(x + 180, 816, state, "green" if state == "正常" else "red")


def settings(d: base.Drawing) -> None:
    panel(d, 280, 185, 1287, 74, "成员与权限", "组织管理、角色授权和审计集中在设置中。")
    d.text(306, 245, "组织与部门       成员       角色与权限       OAuth 连接       操作审计", 13, "#64748B", 600)
    panel(d, 280, 278, 1287, 617, "成员目录", "按部门、角色、账号状态筛选；修改会进入审计。")
    search(d, 301, 380, 686, "搜索姓名或邮箱")
    d.text(1030, 406, "部门：全部  ▾      角色：全部  ▾", 12, "#64748B")
    for i, (name, detail, role) in enumerate([("张华", "销售部 · zhanghua@ipx.cn", "管理员"),
                                              ("李明", "财务部 · liming@ipx.cn", "审批人"),
                                              ("王宁", "法务部 · wangning@ipx.cn", "成员"),
                                              ("赵敏", "研发部 · zhaomin@ipx.cn", "成员")]):
        row(d, 301, 449 + i * 99, 1243, name, detail, "正常", role)


def render(key: str, label: str) -> None:
    d = base.Drawing()
    data = base.PAGES.get(key)
    if key == "chat":
        base.chrome(d, key, label, "提出问题、观察执行并核对来源。", "新对话")
        chat(d)
    else:
        assert data
        base.chrome(d, key, label, data["sub"], data["action"])
        if key == "home":
            home(d)
        elif key in DIRECTORIES:
            directory(d, key)
        elif key in ("collaborations", "datasources", "workflows"):
            process(d, key)
        elif key == "workspace":
            knowledge(d)
        elif key in ("agent-workspaces", "artifacts"):
            files(d, key)
        elif key in ("memory", "approvals"):
            ledger(d, key)
        elif key == "monitor":
            monitor(d)
        elif key == "settings":
            settings(d)
        else:
            raise ValueError(key)
    svg = d.svg().replace('width="1600" height="960" viewBox="0 0 1600 960"',
                          'width="1358" height="960" viewBox="242 0 1358 960"')
    path = ROOT / f"{key}.svg"
    path.write_text(svg, encoding="utf-8")
    ET.parse(path)


def main() -> None:
    pages = [(key, label) for _, items in base.NAV for key, label in items]
    for key, label in pages:
        render(key, label)
    cards = ''.join(f'<a href="{key}.svg" target="_blank"><img src="{key}.svg" alt="{escape(label)} 内容区设计稿"><strong>{escape(label)}</strong></a>'
                    for key, label in pages)
    (ROOT / "index.html").write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPX AI 工作区设计</title><style>body{font:15px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;background:#f3f6fb;color:#172033;margin:0;padding:32px}header{max-width:1480px;margin:auto auto 28px}h1{margin:0 0 8px}p{color:#64748b;margin:0}.grid{max-width:1480px;margin:auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:18px}a{display:grid;gap:10px;padding:10px;background:white;border:1px solid #dce3ec;border-radius:10px;color:#172033;text-decoration:none}a:hover{border-color:#2563eb;box-shadow:0 4px 20px #1e40af1a}img{width:100%;aspect-ratio:1.45;object-fit:cover;object-position:top left;border:1px solid #e2e8f0;border-radius:5px}strong{padding:0 4px 3px}</style><header><h1>IPX · AI 工作区内容设计</h1><p>保留现有侧边栏，仅重排右侧内容区。18 张独立设计稿；任务、依据、审批和执行状态优先。点击缩略图查看完整 SVG。示例数据不代表真实状态。</p></header><div class="grid">'''+cards+'</div></html>', encoding="utf-8")
    (ROOT / "README.md").write_text("# IPX · AI 工作区内容设计\n\n[打开 18 页总览](index.html)。侧边栏保持当前网页实现，不在设计稿中更改。\n\n设计原则：一个任务入口；Agent 执行过程可见；知识回答可查来源；高风险操作显示审批快照；失败任务给出恢复入口；按页面任务组织信息，避免所有页面都堆统计卡和表格。\n\n示例数据仅用于排版讨论。设计稿尚未改动 Web 代码。\n", encoding="utf-8")
    with ZipFile(ROOT / "ipx-ai-content-18-pages.zip", "w", ZIP_DEFLATED) as archive:
        for path in sorted(ROOT.glob("*.svg")):
            archive.write(path, path.name)
        for name in ("index.html", "README.md"):
            archive.write(ROOT / name, name)
    print(f"Generated {len(pages)} UI drawings")


if __name__ == "__main__":
    main()
