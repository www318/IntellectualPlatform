"""Run local counter QA with an optional reviewed repair. No model or project writes."""

import argparse
import io
import json
import zipfile
from pathlib import Path

from scripts.static_delivery import LIMIT, canonical, package, publish, sha
from services.agent_runtime.fix_loop import build_fix_tasks, parse_verdict

PLAN = [
    (None, 0),
    ("inc", 1),
    ("inc", 2),
    ("dec", 1),
    ("reset", 0),
    ("dec", -1),
    ("reset", 0),
]
GOAL = "计数器支持加一、减一、负数和重置"
URL = "http://127.0.0.1:14999/index.html"


def browser_checks(source):
    from playwright.sync_api import sync_playwright

    blocked, errors, values = [], [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            ctx = browser.new_context(service_workers="block", accept_downloads=False)
            page = ctx.new_page()
            page.set_default_timeout(4000)

            def serve(route):
                if route.request.url == URL and route.request.method == "GET":
                    return route.fulfill(
                        body=source,
                        content_type="text/html; charset=utf-8",
                        headers={
                            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
                        },
                    )
                blocked.append(route.request.resource_type)
                route.abort()

            ctx.route("**/*", serve)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("popup", lambda popup: blocked.append("popup"))
            page.on(
                "console",
                lambda message: (
                    errors.append(message.text) if message.type == "error" else None
                ),
            )
            page.goto(URL)
            for button, _ in PLAN:
                if button:
                    page.locator("#" + button).click()
                values.append(page.locator("#value").inner_text())
            if errors or blocked or page.url != URL:
                raise ValueError("unexpected browser activity or script error")
            return values
        finally:
            browser.close()


def verdict(source, check):
    values = check(source)
    if len(values) != len(PLAN):
        raise ValueError("incomplete browser checks")
    checks = []
    for i, ((button, expected), actual) in enumerate(zip(PLAN, values), 1):
        ok = actual == str(expected)
        checks.append(
            dict(
                id=f"c{i}",
                title=f"{button or 'initial'} → {expected}",
                verdict="PASS" if ok else "FAIL",
                failure_summary="" if ok else f"步骤 {i} 未显示 {expected}",
                evidence=dict(sourceSha256=sha(source), actual=actual[:64]),
            )
        )
    return parse_verdict(json.dumps(dict(checks=checks)), require_failure=False)


def run(
    record,
    digest,
    source,
    *,
    candidate=None,
    repair_budget=0,
    approval=None,
    out=None,
    check=browser_checks,
):
    if repair_budget not in (0, 1) or not 0 < len(source) <= LIMIT:
        raise ValueError("invalid repair budget or source size")
    if record is None and (
        candidate is not None or out is not None or digest is not None
    ):
        raise ValueError("candidate and output require a trusted delivery")
    if candidate is not None:
        package(record, digest, candidate)
    plan = dict(
        goal=GOAL,
        steps=PLAN,
        deliveryDigest=digest,
        sourceSha256=sha(source),
        repairSha256=sha(candidate) if candidate is not None else None,
        repairBudget=repair_budget,
        modelCallBudget=0,
        projectWrite=False,
        output=str(out.resolve()) if out is not None else None,
    )
    report = dict(plan=plan, modelCalls=0, repairs=0, approved=False)

    def stop(state):
        return dict(report, state=state)

    initial = verdict(source, check)
    report["qa"] = initial
    if initial["failed"]:
        report["tasks"] = build_fix_tasks(
            initial,
            qa_run_id=sha(source),
            coder_agent_id="local-review",
            qa_agent_id="local-browser",
        )
        if not repair_budget:
            return stop("budget_exhausted")
        if candidate is None or candidate == source:
            return stop("needs_repair")
        # Bind the review to the exact source, candidate, plan, failed steps and destination.
        review = sha(canonical(dict(plan=plan, failed=initial["failed"])))
        report["reviewDigest"] = review
        if approval is None:
            return stop("needs_approval")
        if approval != review:
            return stop("denied")
        report.update(approved=True, repairs=1)
        source = candidate
        report["regression"] = verdict(source, check)
        if report["regression"]["failed"]:
            return stop("regression_failed")
    elif approval is not None:
        return stop("denied")
    if record is None:
        return stop("qa_passed")
    archive, meta = package(record, digest, source)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        report["artifactQA"] = verdict(z.read(meta["entry"]), check)
    if report["artifactQA"]["failed"]:
        return stop("artifact_failed")
    report["artifactSha256"] = sha(archive)
    if out is None:
        return stop("verified")
    report["release"] = publish(record, digest, source, out)
    return stop("released")


def read_page(path):
    with path.open("rb") as stream:
        return stream.read(LIMIT + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--records", type=Path, help="Optional passing delivery export for packaging"
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--digest", help="Trusted digest of the passing delivery")
    parser.add_argument(
        "--source-sha256",
        required=True,
        help="Trusted digest of the initial local sample",
    )
    parser.add_argument(
        "--candidate", type=Path, help="Previously reviewed single-page repair"
    )
    parser.add_argument("--repair-budget", type=int, choices=[0, 1], default=0)
    parser.add_argument(
        "--approve", help="Review digest from a previous needs_approval result"
    )
    parser.add_argument(
        "--release-to",
        type=Path,
        help="Explicitly authorize creating this new ZIP only",
    )
    args = parser.parse_args()
    source = read_page(args.source)
    if sha(source) != args.source_sha256:
        parser.error("initial source mismatch")
    record = None
    if args.records:
        rows = json.loads(args.records.read_text(encoding="utf-8"))
        matches = [r for r in rows if r["digest"] == args.digest]
        if not args.digest or len(matches) != 1:
            parser.error("select one trusted delivery with --digest")
        record = matches[0]
    elif args.digest or args.candidate or args.release_to or args.approve:
        parser.error("QA-only mode cannot approve repairs or publish without --records")
    result = run(
        record,
        args.digest,
        source,
        candidate=read_page(args.candidate) if args.candidate else None,
        repair_budget=args.repair_budget,
        approval=args.approve,
        out=args.release_to,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["state"] in ("released", "verified", "qa_passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
