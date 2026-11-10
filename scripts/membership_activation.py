"""The immutable, remote release tag recording the first membership write deployment.

The origin ref is authoritative; a missing local cache never proves non-activation.
This tag is written before the first writer update, so a partly failed deployment
cannot erase its rollback obligation. It is never moved or deleted by this module.
"""

import re
import subprocess
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = "membership-writes-v1"
REF = f"refs/tags/{TAG}"
WRITE_KEY = "KNORIA_MEMBERSHIP_WRITES"
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class Unknown(RuntimeError):
    pass


def switch(value: object) -> bool:
    """Match Settings and infrastructure: other boolean spellings are not this protocol."""
    if not isinstance(value, str) or value not in {"0", "1"}:
        raise Unknown("membership: the write setting must be exactly 0 or 1")
    return value == "1"


def deployed_writes(environment: Mapping[str, object]) -> bool:
    if (
        "KNORIA_MEMBERSHIP_READER_VERSION" in environment
        and environment["KNORIA_MEMBERSHIP_READER_VERSION"] != "1"
    ):
        raise Unknown("membership: the deployed reader protocol cannot be identified")
    if WRITE_KEY in environment:
        enabled = switch(environment[WRITE_KEY])
        if environment.get("KNORIA_SPEC_ENGINE") == "llm_membership" and not enabled:
            raise Unknown("membership: the deployed membership writer contradicts writes=0")
        return enabled
    if (
        environment.get("KNORIA_MEMBERSHIP_READER_VERSION")
        or environment.get("KNORIA_SPEC_ENGINE") == "llm_membership"
    ):
        raise Unknown("membership: the deployed release has no identifiable write gate")
    return False  # a release from before membership has no writer


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except OSError, subprocess.TimeoutExpired:
        raise Unknown("membership: cannot verify the release tag") from None


def _local(root: Path) -> str:
    present = _git(root, "show-ref", "--verify", "--quiet", REF)
    if present.returncode == 1 and not present.stderr.strip():
        return ""
    if present.returncode:
        raise Unknown("membership: the local activation reference is unreadable")
    result = _git(root, "rev-parse", "--verify", "--quiet", REF)
    value = result.stdout.strip()
    if result.returncode or not _OID.fullmatch(value):
        raise Unknown("membership: the local activation tag is unreadable")
    return value


def _commit(root: Path, remote_object: str, peeled: str | None) -> str:
    """Validate the advertised ref's object, including a tag absent from this clone."""
    present = _git(root, "cat-file", "-e", remote_object)
    if present.returncode:
        fetched = _git(root, "fetch", "--no-tags", "--no-write-fetch-head", "origin", REF)
        if fetched.returncode:
            raise Unknown("membership: the remote activation object cannot be verified")
    result = _git(root, "rev-parse", "--verify", "--quiet", f"{remote_object}^{{commit}}")
    commit = result.stdout.strip()
    if result.returncode or not _OID.fullmatch(commit) or (peeled and commit != peeled):
        raise Unknown("membership: the activation tag does not identify a verified commit")
    return commit


def read(root: Path = ROOT) -> str:
    """Return an origin-confirmed activation commit, or confirmed absence; never guess."""
    result = _git(root, "ls-remote", "--exit-code", "origin", REF, f"{REF}^{{}}")
    if result.returncode == 2 and not result.stdout.strip() and not result.stderr.strip():
        remote_object, peeled = "", None
    elif result.returncode == 0:
        references: dict[str, str] = {}
        for line in result.stdout.splitlines():
            parts = line.split()
            if (
                len(parts) != 2
                or parts[1] not in {REF, f"{REF}^{{}}"}
                or parts[1] in references
                or not _OID.fullmatch(parts[0])
            ):
                raise Unknown("membership: the remote activation tag is malformed")
            references[parts[1]] = parts[0]
        if REF not in references:
            raise Unknown("membership: the remote activation tag is missing its reference")
        remote_object, peeled = references[REF], references.get(f"{REF}^{{}}")
    else:
        raise Unknown("membership: cannot establish the remote activation tag's state")
    local = _local(root)
    if local and local != remote_object:
        raise Unknown("membership: local and remote activation tags disagree")
    return _commit(root, remote_object, peeled) if remote_object else ""


def activated(environment: Mapping[str, object], root: Path = ROOT) -> bool:
    """An enabled live writer without its durable tag is unknown, not an empty history."""
    commit = read(root)
    if deployed_writes(environment) and not commit:
        raise Unknown("membership: deployed writers are enabled without their activation tag")
    return bool(commit)


def mark(root: Path = ROOT) -> str:
    """Called only by the final deployment step, after every admission check passed."""
    previous = read(root)
    if previous:
        return previous
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    commit = head.stdout.strip()
    if head.returncode or not _OID.fullmatch(commit):
        raise Unknown("membership: the candidate commit cannot be identified")
    # A normal tag push cannot replace an existing remote tag. Even an ambiguous
    # push response is reconciled by rereading origin before any writer can change.
    # The server may have accepted a push whose acknowledgement was lost.
    # Only the authoritative read below can admit a writer after that.
    with suppress(Unknown):
        _git(root, "push", "origin", f"{commit}:{REF}")
    if read(root) != commit:
        raise Unknown("membership: first activation was not confirmed at the candidate")
    # A cache only; failure cannot remove the authoritative remote marker.
    saved = _git(root, "update-ref", REF, commit, "")
    if saved.returncode and _local(root) != commit:
        raise Unknown("membership: the activation was recorded but its local cache is unavailable")
    return commit
