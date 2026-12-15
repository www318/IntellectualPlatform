"""Build or promote one self-contained fix-loop page. Never execute project scripts."""

import argparse
import hashlib
import io
import json
import os
import platform
import tempfile
import zipfile
from pathlib import Path

LIMIT = 2 * 1024 * 1024
RECIPE = "static-html-zip-v1"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def package(record, expected, source):
    # Match record_run_delivery's digest, including legacy records without operation_id.
    payload = {
        k: v
        for k, v in record.items()
        if k not in {"id", "created_at", "created_by", "digest"}
    }
    if payload.get("operation_id") is None:
        payload.pop("operation_id", None)
    if record["digest"] != expected or sha(canonical(payload)) != expected:
        raise ValueError("delivery digest mismatch")
    if record["status"] != "passed" or record.get("unresolved"):
        raise ValueError("delivery has not passed")
    build = record["build"]
    manifest = build["manifest"]
    files = manifest["files"]
    pin = sha(
        canonical(
            dict(baseCommit=build["baseCommit"], branch=build["branch"], files=files)
        )
    )
    if (
        build["algorithm"] != "sha256-stable-json(manifest)"
        or pin != build["sha256"]
        or pin != manifest["sha256"]
    ):
        raise ValueError("manifest mismatch")
    if len(files) != 1 or files[0]["path"] != "public/index.html":
        raise ValueError("requires a single public/index.html")
    if (
        not source
        or len(source) > LIMIT
        or len(source) != files[0]["bytes"]
        or sha(source) != files[0]["sha256"]
    ):
        raise ValueError("source mismatch")
    metadata = dict(
        recipe=RECIPE,
        deliveryDigest=expected,
        runId=record["run_id"],
        baseCommit=build["baseCommit"],
        manifestSha256=pin,
        entry="index.html",
        sourceSha256=sha(source),
    )
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        for path, data in (("index.html", source), ("build.json", canonical(metadata))):
            entry = zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_STORED)
    return result.getvalue(), metadata


def publish(record, expected, source, output, candidate=None):
    archive, metadata = package(record, expected, source)
    if candidate is not None:
        with candidate.open("rb") as stream:
            if stream.read(len(archive) + 1) != archive:
                raise ValueError("artifact mismatch")
    # Publish the verified bytes only. Never replace an earlier release or follow a destination link.
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        stage = Path(folder) / "artifact.zip"
        stage.write_bytes(archive)
        if stage.read_bytes() != archive:
            raise ValueError("staged artifact mismatch")
        os.link(stage, output)
    return dict(
        **metadata,
        artifactSha256=sha(archive),
        artifactBytes=len(archive),
        output=str(output),
        python=platform.python_version(),
        dependencies="stdlib",
        action="promote" if candidate is not None else "build",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, help="exported run deliveries JSON array")
    parser.add_argument("source", type=Path, help="snapshot of public/index.html")
    parser.add_argument(
        "output", type=Path, help="new ZIP path in an existing directory"
    )
    parser.add_argument(
        "--digest", required=True, help="trusted delivery digest from API or DB"
    )
    parser.add_argument(
        "--promote", type=Path, help="require byte equality with this tested ZIP"
    )
    args = parser.parse_args()
    try:
        records = json.loads(args.records.read_text(encoding="utf-8"))
        (record,) = [row for row in records if row["digest"] == args.digest]
        with args.source.open("rb") as stream:
            source = stream.read(LIMIT + 1)
        report = publish(record, args.digest, source, args.output, args.promote)
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        AttributeError,
        IndexError,
    ) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
