"""What a build takes is what was reviewed: every base image by its digest, every file a
Dockerfile downloads by its SHA-256, every Python package by its hash (the Lambda bundle
from uv.lock, the OCR image from its compiled requirements), and uv at one version."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[2]
DOCKERFILES = sorted(
    [*ROOT.glob("packages/*/Dockerfile"), *ROOT.glob("packages/apps/*/Dockerfile")]
)


def test_every_image_a_dockerfile_builds_on_is_named_by_its_digest():
    assert DOCKERFILES
    for dockerfile in DOCKERFILES:
        text = dockerfile.read_text()
        images = re.findall(r"^FROM\s+(\S+)", text, re.M)
        # A stage built above (FROM ... AS name) is copied from by its name, not an image.
        stages = set(re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", text, re.M | re.I))
        images += [i for i in re.findall(r"COPY\s+--from=(\S+)", text) if i not in stages]
        assert images, dockerfile
        for image in images:
            assert re.search(r"@sha256:[0-9a-f]{64}$", image), f"{dockerfile.parent.name}: {image}"


def test_every_file_a_dockerfile_downloads_is_checked_by_its_sha256():
    for dockerfile in DOCKERFILES:
        text = dockerfile.read_text()
        downloads = re.findall(r"curl [^\n]*-o\s+(\S+)", text)
        for target in downloads:
            assert f'  {target}" | sha256sum -c -' in text, f"{dockerfile.parent.name}: {target}"


def test_the_ocr_image_installs_only_what_its_requirements_hash():
    text = (ROOT / "packages/apps/ocr/Dockerfile").read_text()
    installs = re.findall(r"pip install[^\n]*", text)
    assert installs and all("--require-hashes" in i and "-r " in i for i in installs)
    compiled = (ROOT / "packages/apps/ocr/requirements.txt").read_text()
    packages = re.findall(r"^([a-z0-9][a-z0-9._-]*)==", compiled, re.M)
    blocks = re.split(r"\n(?=[a-z0-9])", compiled.strip())
    assert packages and all("--hash=sha256:" in b for b in blocks if not b.startswith("#"))
    # What requirements.in pins, its comments (why a version stays) aside.
    pins = [
        line.split("#", 1)[0].strip()
        for line in (ROOT / "packages/apps/ocr/requirements.in").read_text().splitlines()
    ]
    for pinned in filter(None, pins):
        assert pinned.lower() in compiled, pinned  # compiled from what requirements.in pins


def test_the_lambda_bundle_installs_each_wheel_by_the_lock_s_hash():
    text = (ROOT / "packages/infra/constructs/python-function.ts").read_text()
    assert "--no-hashes" not in text and "'--require-hashes'" in text


def test_uv_is_one_version_where_it_runs_and_where_the_runtimes_are_built():
    tools = tomllib.loads((ROOT / "mise.toml").read_text())["tools"]
    assert "latest" not in tools.values()
    for runtime in ("steward", "answerer"):
        dockerfile = (ROOT / f"packages/apps/{runtime}/Dockerfile").read_text()
        assert f"ghcr.io/astral-sh/uv:{tools['uv']}@" in dockerfile, runtime
