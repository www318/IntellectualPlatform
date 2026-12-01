"""Render IPX content-only UI concepts. The existing product sidebar is out of scope."""

from __future__ import annotations

import importlib.util
from html import escape
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).parent
SOURCE = ROOT.parent / "design-v2" / "generate.py"
spec = importlib.util.spec_from_file_location("ipx_ui_base", SOURCE)
assert spec and spec.loader
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def workflow(d: base.Drawing) -> None:
    d.card(280, 188, 1287, 66)
    d.text(304, 229, "合同审核与归档", 17, "#172033", 700)
    d.pill(530, 229, "已发布", "green")
    d.text(1210, 228, "版本 v4    最近运行：今天 11:28", 12, "#64748B")
    d.button(1441, 202, "运行", True, 104)
    d.card(280, 274, 875, 621)
    d.text(304, 311, "流程画布", 18, "#172033", 700)
    d.text(945, 309, "缩放 100%    自动排版", 12, "#64748B")
    d.line(280, 329, 1155, 329)
    nodes = [(332, 380, "开始", "触发事件"), (550, 380, "检索文档", "知识库"),
             (770, 380, "风险判断", "条件分支"), (770, 565, "人工审批", "高风险操作"),
             (550, 710, "生成产物", "合同归档"), (332, 710, "通知结果", "飞书消息")]
    for x, y, title, detail in nodes:
        d.card(x, y, 172, 76)
        d.rect(x, y, 5, 76, "#2563EB", radius=2)
        d.text(x + 17, y + 31, title, 14, "#1E293B", 700)
        d.text(x + 17, y + 55, detail, 11, "#64748B")
    for x1, y1, x2, y2 in [(504, 418, 550, 418), (722, 418, 770, 418), (856, 456, 856, 565),
                            (770, 603, 722, 748), (550, 748, 504, 748)]:
        d.line(x1, y1, x2, y2, "#8CA8D5")
    d.card(1175, 274, 392, 621)
    d.text(1200, 312, "节点配置", 18, "#172033", 700)
    d.line(1175, 329, 1567, 329)
    d.text(1200, 373, "选中：人工审批", 13, "#334155", 700)
    for idx, (label, value) in enumerate([("审批人", "法务部负责人"), ("超时时间", "24 小时"),
                                           ("通过后", "生成产物"), ("拒绝后", "结束流程")]):
        y = 412 + idx * 89
        d.text(1200, y, label, 11, "#64748B", 600)
        d.rect(1199, y + 13, 343, 37, "#fff", "#CFD9E6", 5)
        d.text(1212, y + 37, value, 12, "#334155")
    d.text(1200, 833, "执行前会复核工具与审批权限", 11, "#64748B")


def monitor(d: base.Drawing, values: list[tuple[str, str, str]]) -> None:
    base.metrics(d, values)
    d.card(280, 310, 860, 290)
    d.text(304, 347, "任务运行趋势", 18, "#172033", 700)
    d.text(1004, 347, "近 7 天  ▾", 12, "#64748B")
    d.line(316, 544, 1105, 544)
    heights = [82, 113, 98, 145, 128, 176, 150]
    for i, height in enumerate(heights):
        x = 348 + i * 109
        d.rect(x, 544 - height, 36, height, "#80A9F6", radius=4)
        d.rect(x + 39, 544 - int(height * .63), 14, int(height * .63), "#C8DAFF", radius=3)
        d.text(x + 4, 568, f"11/{24+i}", 11, "#94A3B8")
    d.card(280, 620, 860, 275)
    d.text(304, 657, "服务状态", 18, "#172033", 700)
    for i, (service, latency, health) in enumerate([("API / 身份服务", "82 ms", "正常"),
                                                     ("检索 API", "146 ms", "正常"),
                                                     ("Agent Runtime", "2.8 s", "正常"),
                                                     ("ERP MCP Server", "1.9 s", "告警")]):
        y = 697 + i * 44
        d.text(304, y, service, 13, "#334155", 600)
        d.text(800, y, latency, 12, "#64748B")
        d.pill(1030, y, health, "red" if health == "告警" else "green")
        d.line(304, y + 14, 1114, y + 14)
    d.card(1160, 310, 407, 585)
    d.text(1184, 347, "近期告警", 18, "#172033", 700)
    for i, (name, detail) in enumerate([("ERP MCP 延迟升高", "持续 12 分钟 · 高优先级"),
                                        ("文档索引失败 3 次", "数据源：销售政策目录"),
                                        ("模型配额使用 72%", "预计 9 天后达到阈值")]):
        y = 401 + i * 118
        d.pill(1184, y, "告警" if i < 2 else "提醒", "red" if i < 2 else "orange")
        d.text(1184, y + 32, name, 13, "#334155", 700)
        d.text(1184, y + 56, detail, 11, "#64748B")
        d.line(1184, y + 75, 1544, y + 75)
    d.text(1184, 848, "查看完整告警记录  →", 12, "#2563EB", 600)


def settings(d: base.Drawing) -> None:
    tabs = ["组织与部门", "成员", "角色与权限", "OAuth 连接", "操作审计"]
    d.card(280, 188, 1287, 58)
    x = 304
    for i, tab in enumerate(tabs):
        d.text(x, 225, tab, 13, "#2563EB" if i == 1 else "#64748B", 700 if i == 1 else 500)
        if i == 1:
            d.rect(x, 242, 27, 3, "#2563EB", radius=1)
        x += len(tab) * 16 + 40
    d.card(280, 266, 1287, 629)
    d.text(305, 306, "成员管理", 18, "#172033", 700)
    d.text(306, 334, "按姓名、邮箱、部门与角色查询；权限变更会写入审计。", 12, "#64748B")
    d.rect(306, 357, 520, 38, "#fff", "#CFD9E6", 6)
    d.text(322, 382, "搜索成员姓名或邮箱", 12, "#94A3B8")
    d.rect(843, 357, 174, 38, "#fff", "#CFD9E6", 6)
    d.text(858, 382, "部门：全部  ▾", 12, "#64748B")
    d.rect(1030, 357, 174, 38, "#fff", "#CFD9E6", 6)
    d.text(1045, 382, "角色：全部  ▾", 12, "#64748B")
    d.rect(306, 416, 1234, 43, "#F3F6FA", radius=5)
    for x, label in zip([326, 705, 944, 1167, 1380], ["成员", "部门", "角色", "状态", "操作"]):
        d.text(x, 443, label, 12, "#64748B", 600)
    rows = [("张华", "zhanghua@ipx.cn", "销售部", "管理员"),
            ("李明", "liming@ipx.cn", "财务部", "审批人"),
            ("王宁", "wangning@ipx.cn", "法务部", "成员"),
            ("赵敏", "zhaomin@ipx.cn", "研发部", "成员")]
    for i, (name, email, department, role) in enumerate(rows):
        y = 491 + i * 82
        d.rect(326, y - 16, 32, 32, "#DBEAFE", radius=16)
        d.text(337, y + 6, name[0], 12, "#2563EB", 700)
        d.text(369, y - 1, name, 13, "#334155", 700)
        d.text(369, y + 20, email, 11, "#94A3B8")
        d.text(705, y + 5, department, 13, "#475569")
        d.text(944, y + 5, role, 13, "#475569")
        d.pill(1167, y + 5, "启用", "green")
        d.text(1380, y + 5, "管理  →", 12, "#2563EB", 600)
        d.line(306, y + 43, 1540, y + 43)


def knowledge(d: base.Drawing) -> None:
    d.card(280, 188, 1287, 77)
    d.text(305, 219, "搜索知识库与文档", 11, "#64748B", 600)
    d.rect(304, 229, 791, 27, "#F8FAFC", "#D7E0EB", 5)
    d.text(318, 248, "输入名称、标签或文档标题…", 11, "#94A3B8")
    d.text(1166, 248, "可见范围：全部  ▾", 12, "#475569")
    for i, (name, count, scope, updated) in enumerate([
        ("产品与销售政策", "286", "销售部门", "今天 10:36"),
        ("企业制度", "174", "全员", "今天 09:12"),
        ("合同与法务", "92", "法务部门", "昨天 18:20"),
        ("技术文档", "732", "研发部门", "昨天 16:08")]):
        x = 280 + (i % 2) * 652
        y = 286 + (i // 2) * 255
        d.card(x, y, 632, 232)
        d.rect(x + 23, y + 22, 40, 40, "#EAF1FF", radius=8)
        d.text(x + 34, y + 49, "知", 16, "#2563EB", 700)
        d.text(x + 78, y + 42, name, 18, "#172033", 700)
        d.text(x + 78, y + 62, f"{count} 份文档 · {scope}", 12, "#64748B")
        d.line(x + 23, y + 87, x + 608, y + 87)
        d.text(x + 23, y + 121, "索引状态", 11, "#64748B")
        d.pill(x + 110, y + 121, "可检索", "green")
        d.text(x + 23, y + 158, f"最近更新：{updated}", 12, "#64748B")
        d.text(x + 493, y + 193, "查看文档  →", 12, "#2563EB", 600)
    d.text(281, 844, "点击知识库后进入文档列表、版本、可见范围和索引状态。", 12, "#64748B")


def render(key: str, label: str) -> None:
    d = base.Drawing()
    data = base.PAGES.get(key)
    if key == "chat":
        base.chrome(d, key, "AI 对话", "在授权知识范围内对话，答案可追溯到原文。", "新建对话")
        base.draw_chat(d)
    else:
        assert data
        base.chrome(d, key, data["title"], data["sub"], data["action"])
        if key == "home":
            base.draw_home(d, data)
        elif key == "workflows":
            workflow(d)
        elif key == "monitor":
            monitor(d, data["metrics"])
        elif key == "settings":
            settings(d)
        elif key == "workspace":
            knowledge(d)
        else:
            base.metrics(d, data["metrics"])
            base.table(d, data)
    svg = d.svg().replace('width="1600" height="960" viewBox="0 0 1600 960"',
                          'width="1358" height="960" viewBox="242 0 1358 960"')
    (ROOT / f"{key}.svg").write_text(svg, encoding="utf-8")


def main() -> None:
    pages = [(key, label) for _, items in base.NAV for key, label in items]
    for key, label in pages:
        render(key, label)
    cards = ''.join(f'<a href="{key}.svg" target="_blank"><img src="{key}.svg" alt="{escape(label)} 内容区设计稿"><strong>{escape(label)}</strong></a>'
                    for key, label in pages)
    (ROOT / "index.html").write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPX 内容区排版设计</title><style>body{font:15px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;background:#f3f6fb;color:#172033;margin:0;padding:32px}header{max-width:1480px;margin:auto auto 28px}h1{margin:0 0 8px}p{color:#64748b;margin:0}.grid{max-width:1480px;margin:auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:18px}a{display:grid;gap:10px;padding:10px;background:white;border:1px solid #dce3ec;border-radius:10px;color:#172033;text-decoration:none}a:hover{border-color:#2563eb;box-shadow:0 4px 20px #1e40af1a}img{width:100%;aspect-ratio:1.45;object-fit:cover;object-position:top left;border:1px solid #e2e8f0;border-radius:5px}strong{padding:0 4px 3px}</style><header><h1>IPX 内容区排版设计</h1><p>侧边栏保持现状；以下 18 张图只展示右侧内容区。点击查看完整 SVG。所有数据均为设计示例。</p></header><div class="grid">'''+cards+'</div></html>', encoding="utf-8")
    (ROOT / "README.md").write_text("# IPX 内容区排版设计\n\n[查看 18 页总览](index.html)。每张图仅显示侧边栏右侧的内容区，现有侧边栏保持不变。\n\n参考信息结构：[Ant Design Pro](https://github.com/ant-design/ant-design-pro) 的仪表盘、列表和详情模板，以及 [shadcn/ui dashboard](https://github.com/shadcn-ui/ui/blob/main/apps/v4/app/%28app%29/examples/dashboard/page.tsx) 的概览卡、表格组合。未复制其代码或视觉素材。\n\n这些是设计稿，示例数据不代表系统当前状态。运行 `python3 generate.py` 可重新生成。\n", encoding="utf-8")
    with ZipFile(ROOT / "ipx-content-only-18-pages.zip", "w", ZIP_DEFLATED) as archive:
        for path in sorted(ROOT.glob("*.svg")):
            archive.write(path, path.name)
        archive.write(ROOT / "index.html", "index.html")
        archive.write(ROOT / "README.md", "README.md")


if __name__ == "__main__":
    main()
