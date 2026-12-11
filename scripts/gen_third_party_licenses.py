"""Write THIRD-PARTY-LICENSES.md: the licenses of what ships, from each ecosystem's own record.

    uv run python scripts/gen_third_party_licenses.py

- Python: the packages `uv export --no-dev --all-packages` names (what the functions and
  runtimes install), their licenses as installed (pip-licenses, in the workspace's venv).
- JavaScript: `pnpm licenses list --prod` (what the web bundle and the CDK app take).
- Rust: `cargo metadata` of packages/search_service (the search service's image).
The workspace's own packages are left out. A license a package's metadata misstates is
corrected in PY_LICENSE_OVERRIDES, with why.
"""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "THIRD-PARTY-LICENSES.md"
# Metadata that says less than the package's license file, or holds that file whole.
PY_LICENSE_OVERRIDES: dict[str, str] = {
    # Their License field is the license's whole text (21 and 201 lines), which no table
    # row holds; their classifiers name it: MIT License, and Apache Software License with
    # the Apache License, Version 2.0 as that text.
    "html5rdf": "MIT",
    "pyshacl": "Apache-2.0",
}
# Images and files the build takes that no package manager records.
OTHER = [
    ("Ontop", "packages/apps/ontop/Dockerfile", "Apache-2.0"),
    ("Trino JDBC driver", "packages/apps/ontop/Dockerfile", "Apache-2.0"),
    (
        "Amazon Corretto 21 (the Ontop image's Java runtime)",
        "packages/apps/ontop/Dockerfile",
        "GPL-2.0 WITH Classpath-exception-2.0 (run unmodified as the runtime)",
    ),
]


def _run(args: list[str], cwd: Path = ROOT) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def python_rows() -> list[tuple[str, str, str, str]]:
    exported = _run(["uv", "export", "--format", "requirements-txt", "--no-dev", "--all-packages"])
    shipped = {
        re.split(r"[=<>; ]", line, maxsplit=1)[0].lower().replace("_", "-")
        for line in exported.splitlines()
        if line and not line.startswith((" ", "#", "-e", ".", "packages/"))
    }
    found = json.loads(
        _run(
            [
                "uv",
                "run",
                "--no-sync",
                "--with",
                "pip-licenses",
                "pip-licenses",
                "--format=json",
                "--with-urls",
            ]
        )
    )
    rows = []
    for p in found:
        name = p["Name"].lower().replace("_", "-")
        if name not in shipped or name.startswith("knoria-"):
            continue
        rows.append(
            (p["Name"], p["Version"], PY_LICENSE_OVERRIDES.get(name, p["License"]), p["URL"])
        )
    return sorted(rows, key=lambda r: r[0].lower())


def npm_rows() -> list[tuple[str, str, str, str]]:
    found = json.loads(_run(["pnpm", "licenses", "list", "--prod", "--json"]))
    rows = []
    for license_name, packages in found.items():
        for p in packages:
            for version in p.get("versions", []) or [""]:
                rows.append((p["name"], version, license_name, p.get("homepage") or ""))
    return sorted(set(rows), key=lambda r: r[0].lower())


def rust_rows() -> list[tuple[str, str, str, str]]:
    found = json.loads(
        _run(
            ["cargo", "metadata", "--format-version", "1", "--locked"],
            ROOT / "packages/search_service",
        )
    )
    members = set(found["workspace_members"])
    return sorted(
        {
            (p["name"], p["version"], p.get("license") or "", p.get("repository") or "")
            for p in found["packages"]
            if p["id"] not in members
        },
        key=lambda r: r[0].lower(),
    )


def table(rows: list[tuple[str, str, str, str]]) -> str:
    lines = ["| Package | Version | License | Source |", "|---|---|---|---|"]
    lines += [f"| {n} | {v} | {lic.replace('|', '/')} | {url} |" for n, v, lic, url in rows]
    return "\n".join(lines)


def main() -> None:
    py, npm, rust = python_rows(), npm_rows(), rust_rows()
    OUT.write_text(
        "# Third-party licenses\n\n"
        "What Knoria's deployed parts take from others, by ecosystem. Written by "
        "`scripts/gen_third_party_licenses.py`; run it again after a dependency changes.\n\n"
        f"## Python ({len(py)})\n\n"
        "The functions' and runtimes' packages (`uv export --no-dev`).\n\n"
        f"{table(py)}\n\n"
        f"## JavaScript ({len(npm)})\n\n"
        "The web app's and the CDK app's (`pnpm licenses list --prod`).\n\n"
        f"{table(npm)}\n\n"
        f"## Rust ({len(rust)})\n\n"
        "The search service (`packages/search_service`, `cargo metadata`), "
        "every crate its lockfile resolves (some only on other platforms).\n\n"
        f"{table(rust)}\n\n"
        "## Images and files\n\n| Component | Where | License |\n|---|---|---|\n"
        + "\n".join(f"| {n} | `{w}` | {lic} |" for n, w, lic in OTHER)
        + "\n"
    )
    print(f"{OUT.name}: Python {len(py)}, JavaScript {len(npm)}, Rust {len(rust)}")


if __name__ == "__main__":
    main()
