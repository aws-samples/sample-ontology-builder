"""Which commit the app stack runs: the one deploy-app stamped on the API function
(KNORIA_COMMIT), not a tag someone has to remember to move. The deployed-app tag is a
cache of it, moved by deploy-app after its deploy succeeds and checked before use:
rollback-check and rollback-to refuse when the two disagree.

    uv run python scripts/deployed_commit.py    # the commit, or why it is not known
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = "deployed-app"


class Unknown(Exception):
    pass


def tag_commit(root: Path = ROOT) -> str:
    """The commit the deployed-app tag is on, "" when there is none."""
    found = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{TAG}^{{commit}}"],
        capture_output=True,
        text=True,
    )
    return found.stdout.strip()


def verified(env: dict[str, str], tagged: str, named: str = "") -> str:
    """The deployed commit: the one the function's environment names, when the tag says
    the same. A function deployed before it was stamped names none: then only the
    operator's `named` commit (what they know runs) is taken, said as unverified."""
    live = env.get("KNORIA_COMMIT", "")
    if not live:
        if named:
            print(f"warning: {named[:12]} is taken as deployed on the operator's word (unstamped)")
            return named
        raise Unknown(
            "the deployed API function carries no KNORIA_COMMIT (deployed before deploy-app"
            " stamped it): name the release it runs (rollback-check REF, rollback-to --running"
            " REF)"
        )
    if named and named != live:
        raise Unknown(f"named {named[:12]}, but the deployed API function runs {live[:12]}")
    if tagged != live:
        raise Unknown(
            f"the {TAG} tag is on {tagged[:12] or 'nothing'}, the deployed API function runs"
            f" {live[:12]}: find out which is right, then git tag -f {TAG} {live[:12]}"
        )
    return live


def commit_of(ref: str, root: Path = ROOT) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def deployed_env() -> dict[str, str]:
    """The API function's environment (read-only, the operator's AWS credentials)."""
    import boto3

    sys.path.insert(0, str(Path(__file__).parent))
    from knoria_ops import deployed_function

    config = boto3.client("lambda").get_function_configuration(
        FunctionName=deployed_function("ApiFunction")
    )
    variables: dict[str, str] = config.get("Environment", {}).get("Variables", {})
    return variables


def deployed(named: str = "", root: Path = ROOT) -> str:
    return verified(deployed_env(), tag_commit(root), commit_of(named, root) if named else "")


if __name__ == "__main__":
    try:
        print(deployed())
    except Unknown as error:
        sys.exit(f"deployed commit: {error}")
