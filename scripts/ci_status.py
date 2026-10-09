"""The gate of record's verdict: GitLab CI's pipelines on main (origin, the company GitLab).

    uv run python scripts/ci_status.py last       # main's last verdict: "<success|failed> <sha>"
    uv run python scripts/ci_status.py green SHA  # exit 0: a pipeline of SHA on main succeeded

The token (read_api) is the machine's, never the repository's: GITLAB_TOKEN in
~/.config/knoria/gitlab.env, as the AWS profile is in aws.env. It is never printed, nor put
on a command line (curl reads the header from stdin). The company GitLab's API is behind
the corporate sign-in as well: the Midway cookie (~/.midway/cookie, `mwinit`) goes with it.
"""

import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any

API = os.environ.get("KNORIA_GITLAB_API", "https://gitlab.aws.dev/api/v4")
PROJECT = os.environ.get("KNORIA_GITLAB_PROJECT", "kr-prototyping/knoria")
TOKEN_FILE = Path.home() / ".config" / "knoria" / "gitlab.env"
COOKIE = Path(os.environ.get("KNORIA_MIDWAY_COOKIE", Path.home() / ".midway" / "cookie"))
# A pipeline that said something of its commit. Running, pending and created ones are still
# to come; a canceled one (by hand: a newer push no longer cancels main's, .gitlab-ci.yml)
# or a skipped one said nothing, so the one before it is read.
VERDICTS = frozenset({"success", "failed"})
# The nightly's pipelines (a schedule on main: oracle 10k, the full mutation run) run none
# of the gate's jobs (.gitlab-ci.yml): their success is no gate's verdict, nor their
# failure a red main. They are not read.
NOT_THE_GATE = frozenset({"schedule"})


def token() -> str:
    # Its own name: a GITLAB_TOKEN another tool sets in the shell is not this one.
    if value := os.environ.get("KNORIA_GITLAB_TOKEN"):
        return value
    if TOKEN_FILE.is_file():
        for line in TOKEN_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GITLAB_TOKEN" and value.strip():
                return value.strip().strip("\"'")
    sys.exit(f"ci-status: no GITLAB_TOKEN (set it in {TOKEN_FILE})")


def pipelines(**query: str) -> list[dict[str, Any]]:
    """main's gate pipelines, newest first, filtered by `query` (sha=...): a scheduled
    one (the nightly) is none."""
    params = urllib.parse.urlencode({"ref": "main", "order_by": "id", "sort": "desc", **query})
    url = f"{API}/projects/{urllib.parse.quote(PROJECT, safe='')}/pipelines?{params}"
    read = subprocess.run(
        ["curl", "-sS", "-L", "--max-time", "30", "-b", str(COOKIE), "-H", "@-", url],
        input=f"PRIVATE-TOKEN: {token()}\n",
        capture_output=True,
        text=True,
    )
    try:
        found = json.loads(read.stdout)
    except json.JSONDecodeError:
        sys.exit(f"ci-status: GitLab sent no JSON (curl {read.returncode}): `mwinit`, then retry")
    if not isinstance(found, list):
        sys.exit(f"ci-status: GitLab refused the read: {str(found.get('message', found))[:200]}")
    return [p for p in found if p.get("source") not in NOT_THE_GATE]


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
