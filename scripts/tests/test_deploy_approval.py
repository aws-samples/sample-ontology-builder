"""scripts/deploy_approval.py: a deploy asked `never` is refused unless the security diff
was written down in docs/SECURITY-CHANGES.md since the deployed commit."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import deploy_approval
finally:
    sys.path.pop(0)

ROW = "+| 나눠 답하는 질문(compound-parts) 보안 diff: 워커에 lambda:InvokeFunction | … | - |"


def test_the_default_is_broadening_whatever_progress_says():
    assert deploy_approval.approval("", "") == ("broadening", "")
    assert deploy_approval.approval("broadening", "") == ("broadening", "")


def test_never_without_a_security_diff_row_since_the_deployed_commit_is_refused():
    found, why = deploy_approval.approval("never", "+| a row about something else | x | - |")
    assert found == "" and "보안 diff" in why
    # A row that was there before (context, or taken away) is not one written for this deploy.
    found, _ = deploy_approval.approval("never", " " + ROW[1:] + "\n-" + ROW[1:])
    assert found == ""


def test_never_with_a_security_diff_row_added_is_taken():
    diff = "+++ b/docs/SECURITY-CHANGES.md\n" + ROW
    assert deploy_approval.approval("never", diff) == ("never", "")


def test_an_approval_cdk_does_not_know_is_refused():
    found, why = deploy_approval.approval("any-change", "")
    assert found == "" and "broadening" in why
