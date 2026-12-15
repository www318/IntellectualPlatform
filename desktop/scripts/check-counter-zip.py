from pathlib import Path
import io, json, hashlib, zipfile
from playwright.sync_api import sync_playwright
import argparse

parser = argparse.ArgumentParser(
    description="Smoke-test the isolated counter ZIP fixture in Chromium"
)
parser.add_argument("archive", type=Path)
parser.add_argument("--sha256", required=True)
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
q = args.out
q.mkdir(parents=True, exist_ok=True)
data = args.archive.read_bytes()
if hashlib.sha256(data).hexdigest() != args.sha256:
    raise SystemExit("unexpected ZIP digest")
if not __debug__:
    raise SystemExit("run without Python optimization")
with zipfile.ZipFile(io.BytesIO(data)) as z:
    assert z.testzip() is None and z.namelist() == ["index.html", "build.json"]
    page = z.read("index.html")
    assert (
        hashlib.sha256(page).hexdigest()
        == json.loads(z.read("build.json"))["sourceSha256"]
    )
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ctx = browser.new_context(service_workers="block")
    url = "http://127.0.0.1:14999/index.html"
    other = []

    def serve(r):
        if r.request.url == url:
            return r.fulfill(body=page, content_type="text/html; charset=utf-8")
        other.append(r.request.url)
        r.abort()

    ctx.route("**/*", serve)
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(url)
    checks = []
    for button, expected in [
        (None, 0),
        ("inc", 1),
        ("inc", 2),
        ("dec", 1),
        ("reset", 0),
        ("dec", -1),
        ("reset", 0),
    ]:
        if button:
            p.locator("#" + button).click()
        actual = p.locator("#value").inner_text()
        assert actual == str(expected), (button, actual)
        checks.append([button, actual])
    assert not errors and not other, (errors, other)
    p.screenshot(path=q / "counter.png")
    result = dict(
        checks=checks,
        errors=errors,
        extraRequests=other,
        chromium=browser.version,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    (q / "browser.json").write_text(json.dumps(result, indent=2))
    print(result)
    browser.close()
