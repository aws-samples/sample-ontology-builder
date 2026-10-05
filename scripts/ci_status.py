"""The gate of record's verdict: GitLab CI's pipelines on main (origin, the company GitLab).

    uv run python scripts/ci_status.py last       # main's last verdict: "<success|failed> <sha>"
    uv run python scripts/ci_status.py green SHA  # exit 0: a pipeline of SHA on main succeeded

The token (read_api) is the machine's, never the repository's: GITLAB_TOKEN in
~/.config/knoria/gitlab.env, as the AWS profile is in aws.env. It is never printed.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("KNORIA_GITLAB_API", "https://gitlab.aws.dev/api/v4")
PROJECT = os.environ.get("KNORIA_GITLAB_PROJECT", "kr-prototyping/knoria")
TOKEN_FILE = Path.home() / ".config" / "knoria" / "gitlab.env"
# A pipeline that said something of its commit. Running, pending and created ones are still
# to come; a canceled one (a newer push to main cancels the one before it) or a skipped one
# said nothing, so the one before it is read.
VERDICTS = frozenset({"success", "failed"})


def token() -> str:
    if value := os.environ.get("GITLAB_TOKEN"):
        return value
    if TOKEN_FILE.is_file():
        for line in TOKEN_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GITLAB_TOKEN" and value.strip():
                return value.strip().strip("\"'")
    sys.exit(f"ci-status: no GITLAB_TOKEN (set it in {TOKEN_FILE})")


def pipelines(**query: str) -> list[dict]:
    """main's pipelines, newest first, filtered by `query` (sha=...)."""
    params = urllib.parse.urlencode({"ref": "main", "order_by": "id", "sort": "desc", **query})
    url = f"{API}/projects/{urllib.parse.quote(PROJECT, safe='')}/pipelines?{params}"
    request = urllib.request.Request(url, headers={"PRIVATE-TOKEN": token()})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main(argv: list[str]) -> int:
    if argv == ["last"]:
        done = [p for p in pipelines(per_page="50") if p["status"] in VERDICTS]
        if not done:
            print("none -")
            return 1
        print(f"{done[0]['status']} {done[0]['sha']}")
        return 0
    if len(argv) == 2 and argv[0] == "green":
        found = pipelines(sha=argv[1], per_page="20")
        return 0 if any(p["status"] == "success" for p in found) else 1
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
