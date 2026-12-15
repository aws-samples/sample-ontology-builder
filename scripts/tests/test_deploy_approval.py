"""scripts/deploy_approval.py: a deploy asked `never` is refused unless the security diff
was written down in docs/operations/security-changes.md since the deployed commit."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import deploy_approval
finally:
    sys.path.pop(0)

ROW = "+- Security diff: Worker may invoke the function for a split question."


def test_the_default_is_broadening_whatever_progress_says():
    assert deploy_approval.approval("", "") == ("broadening", "")
    assert deploy_approval.approval("broadening", "") == ("broadening", "")


def test_never_without_a_security_diff_row_since_the_deployed_commit_is_refused():
    found, why = deploy_approval.approval("never", "+| a row about something else | x | - |")
    assert found == "" and "security change" in why
    # A row that was there before (context, or taken away) is not one written for this deploy.
    found, _ = deploy_approval.approval("never", " " + ROW[1:] + "\n-" + ROW[1:])
    assert found == ""


def test_never_with_a_security_diff_row_added_is_taken():
    diff = "+++ b/docs/operations/security-changes.md\n" + ROW
    assert deploy_approval.approval("never", diff) == ("never", "")


def test_an_approval_cdk_does_not_know_is_refused():
    found, why = deploy_approval.approval("any-change", "")
    assert found == "" and "broadening" in why


def test_migration_preserves_real_legacy_entries_and_requires_new_english_rows(
    tmp_path, monkeypatch
):
    import subprocess

    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def commit(message):
        git("add", ".")
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.org",
            "commit",
            "-qm",
            message,
        )
        return git("rev-parse", "HEAD")

    git("init", "-q")
    old = tmp_path / deploy_approval.LEGACY_LEDGER
    old.parent.mkdir(parents=True)
    existing = "- 보안 diff: initial role grant\n"
    old.write_text(existing)
    commit("earlier release")
    git("tag", "deployed-app")
    old.write_text(existing + "- 보안 diff: second role grant\n")
    end = commit("reviewed legacy change")
    monkeypatch.setattr(deploy_approval, "LEGACY_END", end)
    new = tmp_path / deploy_approval.LEDGER
    new.parent.mkdir(parents=True)
    new.write_text("# Security diff\nRead the previous ledger before deployment.\n")
    old.unlink()
    commit("move ledger")
    # An actual change since the old release still counts, but the move itself never does.
    assert deploy_approval.approval("never", deploy_approval.recorded_changes()) == ("never", "")
    git("tag", "-f", "deployed-app", end)
    assert deploy_approval.approval("never", deploy_approval.recorded_changes())[0] == ""
    new.write_text(new.read_text() + "- Security diff: \n")
    commit("empty label")
    assert deploy_approval.approval("never", deploy_approval.recorded_changes())[0] == ""
    row = "- Security diff: Worker role may read the approved asset.\n"
    new.write_text(new.read_text() + row)
    release = commit("approved role change")
    assert deploy_approval.approval("never", deploy_approval.recorded_changes()) == ("never", "")
    with monkeypatch.context() as shallow:
        shallow.setattr(deploy_approval, "LEGACY_END", "original-not-in-shallow-clone")
        assert deploy_approval.approval("never", deploy_approval.recorded_changes()) == (
            "never",
            "",
        )
    git("tag", "-f", "deployed-app", release)
    new.write_text(new.read_text() + row)
    commit("copied historic approval")
    assert deploy_approval.approval("never", deploy_approval.recorded_changes())[0] == ""
