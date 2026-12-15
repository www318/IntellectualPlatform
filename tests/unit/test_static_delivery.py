import io
import zipfile

import pytest

from scripts.static_delivery import canonical, package, publish, sha

PAGE = b"<html>demo</html>"


def example(status="passed", path="public/index.html"):
    files = [{"path": path, "bytes": len(PAGE), "sha256": sha(PAGE)}]
    meta = {"baseCommit": "a" * 40, "branch": "demo"}
    digest = sha(canonical(dict(**meta, files=files)))
    build = dict(
        **meta,
        algorithm="sha256-stable-json(manifest)",
        sha256=digest,
        manifest=dict(sha256=digest, files=files),
    )
    row = dict(run_id="demo", status=status, build=build)
    return dict(row, digest=sha(canonical(row)), operation_id=None)


def test_repeatable_and_no_overwrite(tmp_path):
    row = example()
    args = row, row["digest"], PAGE
    candidate = tmp_path / "candidate.zip"
    release = tmp_path / "final.zip"
    first = publish(*args, candidate)
    second = publish(*args, release, candidate)
    assert (
        first["artifactSha256"] == second["artifactSha256"] == sha(release.read_bytes())
    )
    assert first["manifestSha256"] != first["artifactSha256"]
    with zipfile.ZipFile(io.BytesIO(release.read_bytes())) as archive:
        assert archive.namelist() == ["index.html", "build.json"]
        assert archive.read("index.html") == PAGE
    with pytest.raises(FileExistsError):
        publish(*args, release, candidate)


@pytest.mark.parametrize(
    "modify",
    [lambda b: b[:-1], lambda b: b + b"x", lambda b: b.replace(PAGE, b"x" * len(PAGE))],
)
def test_corruption_blocks_promotion(tmp_path, modify):
    row = example()
    args = row, row["digest"], PAGE
    candidate = tmp_path / "candidate.zip"
    release = tmp_path / "final.zip"
    candidate.write_bytes(modify(package(*args)[0]))
    with pytest.raises(ValueError, match="artifact mismatch"):
        publish(*args, release, candidate)
    assert not release.exists()


def test_untrusted_inputs():
    row = example()
    with pytest.raises(ValueError, match="source mismatch"):
        package(row, row["digest"], PAGE + b"x")
    with pytest.raises(ValueError, match="delivery digest"):
        package(dict(row, run_id="other"), row["digest"], PAGE)
    for bad in (example(status="failed"), example(path="../index.html")):
        with pytest.raises(ValueError):
            package(bad, bad["digest"], PAGE)
    row["build"]["manifest"]["sha256"] = "0" * 64
    row["digest"] = sha(
        canonical({k: v for k, v in row.items() if k not in ("digest", "operation_id")})
    )
    with pytest.raises(ValueError, match="manifest mismatch"):
        package(row, row["digest"], PAGE)


@pytest.mark.parametrize(
    "case,expected",
    [
        ("zero", "budget_exhausted"),
        ("missing", "needs_approval"),
        ("reject", "denied"),
        ("moved", "denied"),
        ("changed", "denied"),
        ("regression", "regression_failed"),
        ("artifact", "artifact_failed"),
        ("ok", "released"),
    ],
)
def test_counter_gate(tmp_path, case, expected):
    from scripts.counter_qa import run

    record = example()
    source = b"broken"
    output = tmp_path / "release.zip"
    good = ["0", "1", "2", "1", "0", "-1", "0"]
    bad = ["0", "1", "2", "2", "0", "0", "0"]
    args = dict(
        record=record,
        digest=record["digest"],
        source=source,
        candidate=PAGE,
        out=output,
        repair_budget=1,
    )
    review = run(**args, check=lambda _: bad)
    assert not output.exists()
    assert [c["id"] for c in review["qa"]["failed"]] == ["c4", "c6"]
    assert review["tasks"][1]["depends_on"] == ["fix"]
    args["approval"] = review["reviewDigest"]
    if case == "zero":
        args["repair_budget"] = 0
    if case == "missing":
        args["approval"] = None
    if case == "reject":
        args["approval"] = "denied"
    if case == "moved":
        args["out"] = tmp_path / "other.zip"
    if case == "changed":
        args["source"] = b"other"
    calls = []

    def check(page):
        calls.append(page)
        if (
            len(calls) == 1
            or case == "regression"
            or (case == "artifact" and len(calls) == 3)
        ):
            return bad
        return good

    result = run(**args, check=check)
    assert result["state"] == expected
    assert result["modelCalls"] == 0
    assert result["repairs"] == int(case in ("regression", "artifact", "ok"))
    assert len(calls) == {"ok": 3, "regression": 2, "artifact": 3}.get(case, 1)
    if case == "ok":
        assert sha(output.read_bytes()) == result["artifactSha256"]
    else:
        assert not list(tmp_path.iterdir())


def test_qa_before_any_delivery_record(tmp_path):
    from scripts.counter_qa import run

    def good(_):
        return ["0", "1", "2", "1", "0", "-1", "0"]

    assert run(None, None, PAGE, check=good)["state"] == "qa_passed"
    with pytest.raises(ValueError, match="trusted delivery"):
        run(None, None, PAGE, check=good, out=tmp_path / "untrusted.zip")
    with pytest.raises(ValueError, match="incomplete"):
        run(None, None, PAGE, check=lambda _: [])
    assert not list(tmp_path.iterdir())
