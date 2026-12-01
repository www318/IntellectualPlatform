"""Generate the 18 IPX enterprise UI concept sheets as editable SVG files."""

from __future__ import annotations

from html import escape
from pathlib import Path

ROOT = Path(__file__).parent
NAV = [
    ("工作空间", [("home", "工作台"), ("chat", "AI 对话"), ("employees", "数字员工"),
              ("teams", "Agent 团队"), ("collaborations", "协作运行"), ("workspace", "知识库"),
              ("agent-workspaces", "工作区"), ("artifacts", "交付产物")]),
    ("自动化", [("datasources", "数据源"), ("workflows", "工作流"), ("memory", "长期记忆"),
              ("skills", "技能中心"), ("market", "MCP 市场")]),
    ("管理", [("approvals", "审批中心"), ("devices", "本地设备"), ("monitor", "运行监控"),
            ("integrations", "集成配置"), ("settings", "系统设置")]),
]

PAGES = {
    "home": dict(title="工作台", sub="查看企业知识、任务进展和需要处理的审批。", action="新建任务",
                 metrics=[("知识库", "12", "可检索"), ("可用 Agent", "8", "已发布"), ("运行中", "3", "正在处理"), ("待我审批", "2", "需要操作")],
                 main="最近任务", headers=["任务", "执行者", "状态", "更新时间"],
                 rows=[["生成产品介绍 PPT", "市场资料助手", "已完成", "今天 11:36"], ["梳理 Q4 销售数据", "数据分析 Agent", "运行中", "今天 11:20"], ["审查合同付款条款", "合规审查助手", "待审批", "今天 09:47"], ["汇总客户会议纪要", "知识助手", "已完成", "昨天 17:25"]],
                 side="待我审批", side_rows=["合同发送 · 等待批准", "客户资料导出 · 等待批准", "查看全部审批 →"]),
    "employees": dict(title="数字员工", sub="按职责、工具授权和运行状态管理企业 Agent。", action="创建数字员工",
                 metrics=[("全部员工", "8", "已创建"), ("可派任务", "7", "已配置"), ("运行中", "2", "执行任务"), ("待配置", "1", "缺少工具")],
                 main="员工目录", headers=["数字员工 / 职责", "工具与技能", "最近运行", "状态"],
                 rows=[["知识助手 · 政策问答", "检索 / 引用 · 4 项", "今天 11:20", "可派任务"], ["销售分析 Agent · 数据汇总", "CRM / 表格 · 6 项", "今天 10:42", "运行中"], ["合同审阅助手 · 条款审查", "文档 / 审批 · 5 项", "昨天 17:36", "可派任务"], ["报表助手 · 周报生成", "文档 / 图表 · 3 项", "昨天 16:15", "可派任务"]],
                 side="筛选与管理", side_rows=["搜索名称、职责或工具", "工具授权：全部", "运行状态：全部", "选择员工查看详情 →"]),
    "teams": dict(title="Agent 团队", sub="将一个业务目标拆分给多位数字员工协同完成。", action="组建团队",
                 metrics=[("团队", "4", "已配置"), ("协作运行", "28", "本月"), ("运行中", "2", "并行任务"), ("成功率", "96%", "近 30 天")],
                 main="团队目录", headers=["团队", "负责人", "成员", "最近运行"],
                 rows=[["市场研究团队", "市场主管 Agent", "4 位成员", "今天 11:08"], ["客户响应团队", "客户经理 Agent", "3 位成员", "今天 10:26"], ["合规审查团队", "合规主管 Agent", "3 位成员", "昨天 16:20"], ["运营分析团队", "数据主管 Agent", "5 位成员", "昨天 15:04"]],
                 side="发起团队任务", side_rows=["选择团队：市场研究团队", "知识范围：企业知识库", "填写交付目标与截止时间", "启动协作任务 →"]),
    "collaborations": dict(title="协作运行", sub="跟踪团队拆解、成员执行与最终交付。", action="发起协作",
                 metrics=[("进行中", "3", "实时更新"), ("待审批", "1", "需要确认"), ("已完成", "28", "本月"), ("平均耗时", "8.4 分", "近 30 天")],
                 main="运行队列", headers=["协作目标", "团队", "进度", "状态"],
                 rows=[["2026 市场竞品调研", "市场研究团队", "4 / 6 步", "运行中"], ["客户方案材料整理", "客户响应团队", "2 / 4 步", "待审批"], ["Q4 经营分析", "运营分析团队", "5 / 5 步", "已完成"], ["供应商风险评估", "合规审查团队", "6 / 6 步", "已完成"]],
                 side="选中运行 · 市场竞品调研", side_rows=["规划任务 · 已完成", "采集公开资料 · 已完成", "汇总销售数据 · 运行中", "生成报告 · 等待依赖"]),
    "workspace": dict(title="知识库", sub="按权限管理企业知识资产，查看文档索引状态。", action="新建知识库",
                 metrics=[("知识库", "12", "当前租户"), ("文档", "1,284", "已入库"), ("可检索", "1,251", "索引完成"), ("需处理", "33", "索引异常")],
                 main="知识库目录", headers=["知识库", "可见范围", "文档", "更新时间"],
                 rows=[["产品与销售政策", "销售部门", "286 份", "今天 10:36"], ["企业制度", "全员", "174 份", "今天 09:12"], ["合同与法务", "法务部门", "92 份", "昨天 18:20"], ["技术文档", "研发部门", "732 份", "昨天 16:08"]],
                 side="最近文档", side_rows=["7 月燃油赛道金融政策.pdf", "客户合同模板 2026.docx", "产品知识手册 v3.2.pdf", "进入文档管理 →"]),
    "agent-workspaces": dict(title="工作区", sub="为 Agent 提供受控文件、代码和执行上下文。", action="创建工作区",
                 metrics=[("工作区", "9", "已创建"), ("在线会话", "3", "使用中"), ("文件", "482", "受控资源"), ("容量", "42 GB", "已使用")],
                 main="工作区列表", headers=["工作区", "绑定 Agent", "权限", "最近活动"],
                 rows=[["销售分析工作区", "数据分析 Agent", "只读 + 产物写入", "今天 11:28"], ["研发代码工作区", "代码分析 Agent", "只读", "今天 10:03"], ["合同审阅工作区", "合规审查助手", "受限读取", "昨天 17:41"], ["市场研究工作区", "市场资料助手", "只读 + 产物写入", "昨天 16:52"]],
                 side="访问边界", side_rows=["租户与路径双重校验", "操作记录可审计", "文件写入需要授权", "查看权限策略 →"]),
    "artifacts": dict(title="交付产物", sub="统一查看 Agent 和工作流生成的文档、报表与代码。", action="上传产物",
                 metrics=[("全部产物", "246", "当前租户"), ("本周新增", "18", "最近 7 天"), ("共享中", "42", "已授权"), ("待归档", "6", "需处理")],
                 main="产物列表", headers=["名称", "来源任务", "格式", "创建时间"],
                 rows=[["Q4 销售分析报告", "经营数据汇总", "PDF", "今天 11:42"], ["客户方案介绍", "产品介绍生成", "PPTX", "今天 10:18"], ["合同风险清单", "合同审阅", "XLSX", "昨天 17:34"], ["产品文档摘要", "知识整理", "DOCX", "昨天 15:22"]],
                 side="产物操作", side_rows=["预览与下载", "分享范围管理", "版本与来源任务", "归档和保留策略"]),
    "datasources": dict(title="数据源", sub="连接业务系统并管理同步、解析和索引。", action="新建数据源",
                 metrics=[("数据源", "16", "已配置"), ("正常", "13", "最近同步成功"), ("同步中", "2", "后台运行"), ("异常", "1", "需要处理")],
                 main="已配置数据源", headers=["数据源", "连接器", "目标知识库", "最近同步"],
                 rows=[["销售政策目录", "文件系统", "产品与销售政策", "今天 11:05"], ["CRM 客户资料", "PostgreSQL", "客户知识", "今天 10:30"], ["研发 Wiki", "飞书知识库", "技术文档", "今天 09:15"], ["产品手册存储桶", "S3", "产品与销售政策", "异常 · 昨天"]],
                 side="同步运行", side_rows=["销售政策目录 · 成功", "CRM 客户资料 · 成功", "研发 Wiki · 运行中", "查看全部同步记录 →"]),
    "workflows": dict(title="工作流", sub="定义、发布并监控有审批和工具节点的业务流程。", action="创建工作流",
                 metrics=[("已发布", "14", "工作流"), ("运行中", "4", "当前"), ("待审批", "2", "暂停等待"), ("成功率", "98%", "近 30 天")],
                 main="已发布工作流", headers=["工作流", "版本", "最近运行", "状态"],
                 rows=[["合同审核与归档", "v4", "今天 11:28", "运行中"], ["销售周报生成", "v2", "今天 09:04", "已发布"], ["新员工入职", "v3", "昨天 16:30", "已发布"], ["客户方案审批", "v5", "昨天 15:10", "待审批"]],
                 side="流程概览", side_rows=["触发 → 文档检索", "条件判断 → 人工审批", "生成产物 → 飞书通知", "打开可视化编辑器 →"]),
    "memory": dict(title="长期记忆", sub="管理有来源、作用域和有效期的企业记忆。", action="添加记忆",
                 metrics=[("有效记忆", "386", "当前租户"), ("待审核", "12", "候选事实"), ("本月新增", "28", "已批准"), ("到期提醒", "7", "30 天内")],
                 main="记忆条目", headers=["内容摘要", "作用域", "来源", "更新时间"],
                 rows=[["回答政策问题必须标注来源", "全员", "管理员配置", "今天 09:20"], ["销售报表默认按季度汇总", "销售部门", "运行沉淀", "昨天 18:05"], ["合同金额超过阈值需审批", "法务部门", "制度文件", "昨天 14:30"], ["客户名称使用统一简称", "客户团队", "管理员配置", "11 月 26 日"]],
                 side="记忆治理", side_rows=["来源可追溯", "可设置过期时间", "冲突事实待人工处理", "查看审核队列 →"]),
    "skills": dict(title="技能中心", sub="复用已审核的提示规范、工具组合与执行经验。", action="创建技能",
                 metrics=[("已发布", "32", "技能"), ("待审核", "4", "候选"), ("本周调用", "1,246", "次"), ("启用率", "91%", "当前")],
                 main="技能目录", headers=["技能", "作用域", "版本", "最近使用"],
                 rows=[["政策问答规范", "企业", "v3", "今天 11:32"], ["合同风险检查", "法务部门", "v2", "今天 10:40"], ["销售数据分析", "销售 Agent", "v5", "今天 09:14"], ["引用核验", "企业", "v1", "昨天 17:05"]],
                 side="审核队列", side_rows=["新候选 · 客户摘要模板", "更新候选 · 报表规范", "版本回滚可用", "查看全部候选 →"]),
    "market": dict(title="MCP 市场", sub="发现、审核、绑定和监控企业工具。", action="注册 MCP 端点",
                 metrics=[("可用工具", "48", "已启用"), ("端点", "9", "已连接"), ("高风险", "6", "需要审批"), ("异常端点", "1", "需排查")],
                 main="工具目录", headers=["工具", "提供方", "风险等级", "健康状态"],
                 rows=[["knowledge_search", "IPX 内置", "低", "正常"], ["crm_customer_lookup", "CRM Server", "高", "正常"], ["send_contract", "法务 MCP", "高", "正常"], ["erp_order_query", "ERP Server", "中", "异常"]],
                 side="端点管理", side_rows=["CRM Server · 12 个工具", "ERP Server · 8 个工具", "法务 MCP · 6 个工具", "查看端点健康 →"]),
    "approvals": dict(title="审批中心", sub="处理高风险工具调用与工作流决策。", action="查看审批策略",
                 metrics=[("待我审批", "2", "需要处理"), ("今日通过", "8", "已执行"), ("今日拒绝", "1", "已拦截"), ("即将超时", "1", "4 小时内")],
                 main="待审批任务", headers=["操作", "申请人", "风险", "提交时间"],
                 rows=[["发送客户合同", "张华 · 销售部", "高", "今天 11:18"], ["导出客户清单", "李明 · 客户团队", "高", "今天 10:42"], ["修改合同模板", "王宁 · 法务部", "中", "今天 09:36"], ["共享项目资料", "赵敏 · 研发部", "中", "昨天 17:08"]],
                 side="审批详情", side_rows=["工具：send_contract", "参数摘要：客户合同.pdf", "申请人：张华", "拒绝  /  批准"]),
    "devices": dict(title="本地设备", sub="管理用户电脑上的受控运行时与工具授权。", action="注册设备",
                 metrics=[("已注册", "18", "设备"), ("在线", "14", "最近 5 分钟"), ("离线", "3", "等待重连"), ("已吊销", "1", "不可连接")],
                 main="设备目录", headers=["设备", "归属用户", "授权能力", "连接状态"],
                 rows=[["张华的 MacBook", "张华", "文件读取 / 目录浏览", "在线"], ["财务分析工作站", "李明", "文件读取", "在线"], ["研发测试机", "王宁", "目录浏览", "离线"], ["历史笔记本", "赵敏", "无", "已吊销"]],
                 side="设备安全", side_rows=["令牌只在配对时显示", "能力按设备独立授权", "吊销后立即断开", "查看连接日志 →"]),
    "monitor": dict(title="运行监控", sub="查看 Agent、工具、模型和基础设施运行状态。", action="导出报告",
                 metrics=[("今日任务", "1,284", "+12.6%"), ("成功率", "98.4%", "近 24 小时"), ("平均耗时", "2.8 秒", "Agent 响应"), ("待处理告警", "2", "需排查")],
                 main="服务与任务状态", headers=["服务", "健康", "响应时间", "错误率"],
                 rows=[["API / 身份服务", "正常", "82 ms", "0.1%"], ["检索 API", "正常", "146 ms", "0.3%"], ["Agent Runtime", "正常", "2.8 s", "1.2%"], ["ERP MCP Server", "告警", "1.9 s", "4.8%"]],
                 side="近期告警", side_rows=["ERP MCP 延迟升高", "文档索引失败 3 次", "模型配额使用 72%", "查看全部告警 →"]),
    "integrations": dict(title="集成配置", sub="管理飞书、模型和外部业务系统的连接状态。", action="添加集成",
                 metrics=[("已启用", "7", "集成"), ("健康", "6", "可用"), ("待验证", "1", "需处理"), ("今日事件", "2,406", "已接收")],
                 main="集成列表", headers=["集成", "用途", "状态", "最近检查"],
                 rows=[["飞书企业应用", "消息与审批", "正常", "今天 11:40"], ["模型网关", "模型路由", "正常", "今天 11:39"], ["CRM 系统", "客户资料", "正常", "今天 11:36"], ["ERP 系统", "订单查询", "待验证", "今天 09:18"]],
                 side="配置建议", side_rows=["凭证由服务端安全存储", "Webhook 验签已启用", "失败重试与告警", "查看集成日志 →"]),
    "settings": dict(title="系统设置", sub="管理租户、组织成员、角色和安全策略。", action="邀请成员",
                 metrics=[("成员", "126", "在职"), ("组织", "8", "部门"), ("角色", "6", "自定义"), ("审计事件", "1,084", "近 30 天")],
                 main="组织成员", headers=["成员", "部门", "角色", "状态"],
                 rows=[["张华 · zhanghua@ipx.cn", "销售部", "管理员", "启用"], ["李明 · liming@ipx.cn", "财务部", "审批人", "启用"], ["王宁 · wangning@ipx.cn", "法务部", "成员", "启用"], ["赵敏 · zhaomin@ipx.cn", "研发部", "成员", "启用"]],
                 side="设置导航", side_rows=["组织与部门", "成员与角色", "OAuth 连接", "操作审计"]),
}

NAV_LABELS = {key: label for _, group in NAV for key, label in group}


class Drawing:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def rect(self, x: int, y: int, w: int, h: int, fill: str = "#fff", stroke: str = "none", radius: int = 0, extra: str = "") -> None:
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}" {extra}/>' )

    def line(self, x1: int, y1: int, x2: int, y2: int, color: str = "#E2E8F0") -> None:
        self.parts.append(f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{color}" stroke-width="1"/>')

    def text(self, x: int, y: int, value: str, size: int = 14, color: str = "#111827", weight: int = 400, extra: str = "") -> None:
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" {extra}>{escape(value)}</text>')

    def pill(self, x: int, y: int, value: str, kind: str = "blue") -> None:
        colors = {"blue": ("#EAF1FF", "#2563EB"), "green": ("#E9F8EF", "#15803D"), "orange": ("#FFF3E4", "#B45309"), "red": ("#FEEDEC", "#B42318")}
        bg, fg = colors[kind]
        width = max(54, len(value) * 14 + 20)
        self.rect(x, y - 17, width, 25, bg, radius=12)
        self.text(x + 10, y, value, 12, fg, 600)

    def button(self, x: int, y: int, value: str, primary: bool = False, w: int | None = None) -> None:
        width = w or max(100, len(value) * 15 + 34)
        self.rect(x, y, width, 38, "#2563EB" if primary else "#fff", "none" if primary else "#CBD5E1", 7)
        self.text(x + 17, y + 24, value, 13, "#fff" if primary else "#334155", 600)

    def card(self, x: int, y: int, w: int, h: int) -> None:
        self.rect(x, y, w, h, "#fff", "#DCE3EC", 9)

    def svg(self) -> str:
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="960" viewBox="0 0 1600 960">'
                '<style>text{font-family:"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif}</style>'
                + ''.join(self.parts) + '</svg>')


def chrome(d: Drawing, current: str, title: str, sub: str, action: str) -> None:
    d.rect(0, 0, 1600, 960, "#F6F8FB")
    d.rect(0, 0, 242, 960, "#fff")
    d.line(242, 0, 242, 960)
    d.rect(21, 20, 38, 38, "#2563EB", radius=9)
    d.text(31, 46, "IP", 18, "#fff", 700)
    d.text(70, 39, "IPX", 19, "#101828", 700)
    d.text(70, 56, "Intellectual Platform", 10, "#64748B")
    y = 93
    for group, items in NAV:
        d.text(25, y, group, 11, "#8492A6", 700)
        y += 13
        for key, label in items:
            if key == current:
                d.rect(10, y + 3, 222, 32, "#EAF1FF", radius=6)
                d.rect(10, y + 3, 3, 32, "#2563EB", radius=2)
            d.rect(29, y + 15, 10, 10, "none", "#2563EB" if key == current else "#7B899D", 2)
            d.text(51, y + 25, label, 12, "#1D4ED8" if key == current else "#475569", 600 if key == current else 400)
            y += 37
        y += 10
    d.rect(242, 0, 1358, 68, "#fff")
    d.line(242, 68, 1600, 68)
    d.text(280, 42, f"工作空间  /  {title}", 13, "#64748B")
    d.rect(1075, 17, 300, 34, "#F8FAFC", "#D8E0EA", 6)
    d.text(1091, 39, "⌕  搜索知识、任务、Agent…", 12, "#94A3B8")
    d.text(1413, 39, "通知", 12, "#64748B")
    d.rect(1485, 15, 32, 32, "#DBEAFE", radius=16)
    d.text(1493, 36, "王", 13, "#2563EB", 700)
    d.text(1525, 38, "王家宝", 12, "#334155", 600)
    d.text(280, 126, title, 29, "#101828", 700)
    d.text(281, 153, sub, 13, "#66758B")
    d.button(1430, 99, action, True, 137)


def metrics(d: Drawing, values: list[tuple[str, str, str]]) -> None:
    for i, (label, value, detail) in enumerate(values):
        x = 280 + i * 325
        d.card(x, 188, 305, 100)
        d.text(x + 20, 216, label, 12, "#64748B", 600)
        d.text(x + 20, 259, value, 29, "#111827", 700)
        d.text(x + 125, 255, detail, 11, "#94A3B8")


def table(d: Drawing, spec: dict) -> None:
    d.card(280, 310, 860, 585)
    d.text(304, 347, spec["main"], 18, "#172033", 700)
    d.text(1045, 345, "筛选  ▾", 12, "#2563EB", 600)
    d.line(280, 365, 1140, 365)
    d.rect(298, 383, 824, 43, "#F3F6FA", radius=5)
    starts = [312, 572, 785, 971]
    for x, header in zip(starts, spec["headers"]):
        d.text(x, 410, header, 12, "#67758A", 600)
    for idx, row in enumerate(spec["rows"]):
        top = 430 + idx * 92
        for col, (x, value) in enumerate(zip(starts, row)):
            text = value if len(value) < (18 if col == 0 else 16) else value[:(17 if col == 0 else 15)] + "…"
            if col == 3 and text in ("运行中", "已完成", "待审批", "正常", "异常", "在线", "离线", "已吊销", "可派任务", "待配置", "启用", "告警"):
                kind = "green" if text in ("已完成", "正常", "在线", "可派任务", "启用") else "orange" if text in ("运行中", "待审批", "离线", "待配置") else "red"
                d.pill(x, top + 28, text, kind)
            else:
                d.text(x, top + 29, text, 13, "#273449" if col == 0 else "#607087", 600 if col == 0 else 400)
        d.line(298, top + 75, 1122, top + 75)
    d.text(1040, 870, "查看全部  →", 12, "#2563EB", 600)
    d.card(1160, 310, 407, 585)
    d.text(1184, 347, spec["side"], 18, "#172033", 700)
    d.line(1160, 365, 1567, 365)
    for idx, value in enumerate(spec["side_rows"]):
        top = 383 + idx * 105
        d.rect(1181, top, 365, 76, "#F8FAFD", "#E6ECF3", 6)
        d.rect(1195, top + 18, 5, 37, "#7DA9F5", radius=2)
        d.text(1213, top + 32, value, 13, "#334155", 600)
        d.text(1213, top + 53, "查看详情  →", 11, "#7B8BA1")


def draw_home(d: Drawing, spec: dict) -> None:
    metrics(d, spec["metrics"])
    d.card(280, 310, 860, 225)
    d.text(304, 346, "发起任务", 18, "#172033", 700)
    d.rect(301, 365, 817, 98, "#fff", "#C9D5E5", 6)
    d.text(318, 395, "描述要完成的目标，例如：基于最新产品文档生成客户介绍资料…", 13, "#94A3B8")
    d.text(306, 504, "知识范围：企业知识库（全部）   ▾", 12, "#475569")
    d.text(649, 504, "执行者：自动选择 Agent   ▾", 12, "#475569")
    d.button(985, 480, "开始执行", True, 132)
    d.card(1160, 310, 407, 225)
    d.text(1184, 346, "待我审批", 18, "#172033", 700)
    d.line(1160, 365, 1567, 365)
    for i, row in enumerate(spec["side_rows"][:2]):
        y = 392 + i * 63
        d.text(1185, y, row, 13, "#334155", 600)
        d.pill(1470, y, "待处理", "orange")
        d.line(1184, y + 20, 1544, y + 20)
    d.card(280, 553, 860, 342)
    d.text(304, 589, "最近任务", 18, "#172033", 700)
    d.rect(298, 608, 824, 38, "#F3F6FA", radius=5)
    starts = [312, 592, 792, 973]
    for x, header in zip(starts, spec["headers"]):
        d.text(x, 634, header, 12, "#67758A", 600)
    for i, row in enumerate(spec["rows"]):
        y = 677 + i * 51
        for x, value in zip(starts, row):
            d.text(x, y, value, 12, "#334155")
        d.line(298, y + 17, 1122, y + 17)
    d.card(1160, 553, 407, 342)
    d.text(1184, 589, "知识资产", 18, "#172033", 700)
    for i, name in enumerate(["燃油赛道金融政策.pdf", "客户合同模板.docx", "产品知识手册 v3.pdf"]):
        y = 630 + i * 72
        d.rect(1183, y - 19, 30, 34, "#EAF1FF", radius=4)
        d.text(1190, y + 2, "文", 12, "#2563EB", 700)
        d.text(1226, y, name, 12, "#334155", 600)
        d.line(1183, y + 25, 1544, y + 25)


def draw_chat(d: Drawing) -> None:
    d.card(280, 188, 860, 707)
    d.text(304, 224, "当前对话", 18, "#172033", 700)
    d.text(955, 223, "新对话  ＋", 12, "#2563EB", 600)
    d.line(280, 244, 1140, 244)
    d.text(306, 278, "知识范围：产品与销售政策   ▾", 12, "#475569")
    d.text(632, 278, "执行者：知识助手   ▾", 12, "#475569")
    d.rect(589, 335, 525, 57, "#EAF1FF", radius=10)
    d.text(606, 368, "2026 年 7 月燃油赛道个贷政策有哪些变化？", 13, "#24406C")
    d.rect(303, 425, 790, 216, "#F8FAFD", "#E1E8F1", 9)
    d.text(322, 455, "知识助手", 13, "#2563EB", 700)
    for i, line in enumerate(["农行“5 免 3”产品有效期延长至 2026 年 12 月 31 日。", "原非贴息产品调整为零 / 低首付专项产品。", "瑞虎 8PRO 与 8PLUS 新版型更名为“非凡冠军版”。"]):
        d.text(322, 494 + i * 32, line, 13, "#334155")
    d.rect(322, 594, 735, 30, "#EDF4FF", radius=5)
    d.text(335, 614, "来源：7 月燃油赛道政策支持.pdf · 第 1 页  ↗", 12, "#2563EB")
    d.rect(302, 746, 815, 92, "#fff", "#C9D5E5", 7)
    d.text(320, 777, "继续提问，或描述下一步任务…", 13, "#94A3B8")
    d.text(320, 866, "⌘ / Ctrl + Enter 发送", 11, "#94A3B8")
    d.button(976, 847, "发送任务", True, 140)
    d.card(1160, 188, 407, 435)
    d.text(1184, 225, "最近对话", 18, "#172033", 700)
    for i, row in enumerate(["7 月金融政策变化", "合同条款风险审查", "研发周报总结", "销售数据分析"]):
        y = 272 + i * 75
        d.text(1185, y, row, 13, "#334155", 600)
        d.text(1185, y + 22, "知识助手 · 今天 10:36", 11, "#94A3B8")
        d.line(1184, y + 38, 1544, y + 38)
    d.card(1160, 641, 407, 254)
    d.text(1184, 677, "本次任务", 18, "#172033", 700)
    d.text(1184, 716, "引用  3 处", 13, "#475569")
    d.text(1184, 752, "工具调用  knowledge_search", 13, "#475569")
    d.text(1184, 788, "权限范围  产品与销售政策", 13, "#475569")
    d.text(1184, 842, "查看执行轨迹  →", 12, "#2563EB", 600)


def render(key: str) -> None:
    d = Drawing()
    spec = PAGES.get(key)
    if key == "chat":
        chrome(d, key, "AI 对话", "在授权知识范围内对话，答案可追溯到原文。", "新建对话")
        draw_chat(d)
    else:
        assert spec is not None
        chrome(d, key, spec["title"], spec["sub"], spec["action"])
        if key == "home":
            draw_home(d, spec)
        else:
            metrics(d, spec["metrics"])
            table(d, spec)
    (ROOT / f"{key}.svg").write_text(d.svg(), encoding="utf-8")


def main() -> None:
    for _, items in NAV:
        for key, _ in items:
            render(key)
    cards = ''.join(f'<a href="{key}.svg" target="_blank"><img src="{key}.svg" alt="{escape(label)} UI 图"><strong>{escape(label)}</strong></a>'
                    for _, items in NAV for key, label in items)
    (ROOT / "index.html").write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPX 全站 UI 概念图</title><style>body{font:15px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;background:#f3f6fb;color:#172033;margin:0;padding:32px}header{max-width:1480px;margin:auto auto 28px}h1{margin:0 0 8px}p{color:#64748b;margin:0}.grid{max-width:1480px;margin:auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(350px,1fr));gap:18px}a{display:grid;gap:10px;padding:10px;background:white;border:1px solid #dce3ec;border-radius:10px;color:#172033;text-decoration:none}a:hover{border-color:#2563eb;box-shadow:0 4px 20px #1e40af1a}img{width:100%;aspect-ratio:5/3;object-fit:cover;object-position:top left;border:1px solid #e2e8f0;border-radius:5px}strong{padding:0 4px 3px}small{color:#64748b}</style><header><h1>IPX 全站 UI 概念图</h1><p>18 个导航入口的桌面设计稿。点击任意页面查看 1600×960 SVG 原图；内容为示例，不代表已上线功能。</p></header><div class="grid">'''+cards+'</div></html>', encoding="utf-8")
    (ROOT / "README.md").write_text("# IPX 全站 UI 概念图\n\n[打开总览](index.html)；18 张独立 SVG 均可直接在浏览器中查看。\n\n这些是用于讨论布局与信息层级的设计稿，示例数据不代表当前系统实际状态。`generate.py` 可重新生成。\n", encoding="utf-8")


if __name__ == "__main__":
    main()
