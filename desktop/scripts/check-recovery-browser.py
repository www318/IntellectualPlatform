"""Run after npm run build with Python Playwright and Chromium installed.
Uses an isolated profile, a localhost failure fixture and simulated API replies.
"""

import json
import mimetypes
import socket
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
q = root / "build/desktop/qa/p12/r126"
q.mkdir(parents=True, exist_ok=True)
dist = root / "desktop/dist"
assert (dist / "index.html").is_file(), "Build desktop first"
tenant = "alpha"
offline = True
failed = False
calls = []
checks = []
board = {
    "run": dict(
        id="demo",
        project_id="project",
        status="completed",
        team_name="Test",
        objective="test",
    ),
    "tasks": [
        dict(
            task_key="fix",
            column="succeeded",
            title="修复计数器",
            worktree=dict(id="tree", branch="demo", status="removed"),
        )
    ],
}
entry = dict(
    tenant_id=tenant,
    user_id="test",
    view="teams",
    format_version=1,
    project_id="project",
    run_id="demo",
    last_event_seq=2,
    last_status="completed",
    last_synced_at="2026-12-15T01:00:00Z",
)


def route(r):
    u = urlsplit(r.request.url)
    if u.hostname == "localhost":
        f = dist / (u.path.lstrip("/") or "index.html")
        if f.is_file() and f.resolve().is_relative_to(dist):
            return r.fulfill(
                path=f,
                content_type=mimetypes.guess_type(str(f))[0]
                or "application/javascript",
            )
        return r.fulfill(status=404)
    if u.hostname != "127.0.0.1":
        return r.abort()
    h = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "*",
        "Access-Control-Allow-Methods": "GET,OPTIONS,POST",
    }
    if r.request.method == "OPTIONS":
        return r.fulfill(status=204, headers=h)
    calls.append((r.request.method, u.path))
    if offline:
        return r.continue_(url="http://127.0.0.1:" + str(port) + u.path)
    data = []
    if u.path == "/api/auth/me":
        data = dict(
            id="test", tenant_id=tenant, display_name="QA", email="qa@example.test"
        )
    if u.path.endswith("/board"):
        data = board
    if u.path.endswith("/deliveries"):
        data = [
            dict(
                id="first",
                run_id="demo",
                attempt_no=1,
                status="passed",
                build=dict(worktreeId="tree", branch="demo", version="v1"),
            )
        ]
        if failed:
            data.insert(
                0,
                dict(
                    id="second",
                    run_id="demo",
                    attempt_no=2,
                    status="failed",
                    build=dict(worktreeId="tree", branch="demo", version="v2"),
                ),
            )
    if u.path == "/api/projects/project":
        data = dict(id="project", name="演示项目")
    if "health" in u.path:
        data = {"status": "ok"}
    return r.fulfill(json=data, headers=h)


sock = socket.socket()
sock.bind(("127.0.0.1", 0))
port = sock.getsockname()[1]
sock.listen(4)
sock.settimeout(2)
with sync_playwright() as pw:
    b = pw.chromium.launch()
    c = b.new_context(viewport=dict(width=900, height=600))
    c.route("**/*", route)
    seed = (
        'localStorage.setItem("ipx.desktop.token","mock"); localStorage.setItem("ipx.desktop.recovery.v1:alpha:test",JSON.stringify('
        + json.dumps({"version": 1, "entries": [entry]})
        + "))"
    )
    p = c.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.set_default_timeout(36000)

    def check(t):
        p.get_by_text(t, exact=False).first.wait_for()
        checks.append(t)
        print(t)

    try:
        url = "http://localhost:1420/"
        p.goto(url + "seed.txt")
        p.evaluate(seed)
        p.goto(url)
        check("重新连接原会话")
        connection, _ = sock.accept()
        connection.close()
        sock.close()
        assert "演示项目" not in p.locator("body").inner_text()
        p.screenshot(path=q / "offline.png")
        c.set_offline(True)
        offline = False
        c.set_offline(False)
        check("上次交付已通过")
        check("原工作树已移除")
        peer = c.new_page()
        peer.set_default_timeout(6000)
        peer.on("pageerror", lambda e: errors.append(str(e)))
        peer.goto(url)
        peer.get_by_text("上次交付已通过", exact=False).first.wait_for()
        checks.append("two pages same recovery")
        for _ in range(6):
            peer.keyboard.press("Tab")
            assert peer.evaluate(
                "!!document.activeElement.closest('.recovery-dialog')"
            ), peer.evaluate("document.activeElement.outerHTML.slice(0,120)")
        checks.append("focus trapped")
        peer.keyboard.press("Escape")
        peer.locator(".recovery-dialog").wait_for(state="hidden")
        assert p.locator(".recovery-dialog").is_visible()
        checks.append("Escape isolated")
        session = c.new_cdp_session(peer)
        crashes = []
        peer.on("crash", lambda _: crashes.append(True))
        target = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
        root = b.new_browser_cdp_session()
        sid = root.send(
            "Target.attachToTarget", {"targetId": target, "flatten": False}
        )["sessionId"]
        with peer.expect_event("crash", timeout=6000):
            root.send(
                "Target.sendMessageToTarget",
                {
                    "sessionId": sid,
                    "message": json.dumps({"id": 1, "method": "Page.crash"}),
                },
            )
        assert crashes
        checks.append("renderer crash observed")
        peer.close()
        c.set_offline(True)
        check("当前离线")
        failed = True
        c.set_offline(False)
        check("最近通过为尝试 1，但最新尝试 2 未通过")
        assert "上次交付已通过" not in p.locator("body").inner_text()
        p.screenshot(path=q / "missing.png")
        peer = c.new_page()
        peer.set_default_timeout(5500)
        peer.goto(url)
        peer.get_by_text(
            "最近通过为尝试 1，但最新尝试 2 未通过", exact=False
        ).first.wait_for()
        checks.append("second page recovered")
        peer.close()
        tenant = "beta"
        n = len(calls)
        p.reload()
        check("开发工作区")
        assert not p.locator(".recovery-dialog").count()
        assert not any("/demo/" in url for _, url in calls[n:])
        checks.append("tenant isolated")
        assert not errors, errors
        assert all(m == "GET" for m, _ in calls), calls
        (q / "browser.json").write_text(
            json.dumps(
                dict(checks=checks, calls=calls, errors=errors),
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        print(checks, errors[:2])
        b.close()
