"""scripts/deploy_lineage.py: a deploy that does not contain the release running is refused,
unless it is a rollback or its reason is named (a release from main would undo a hotfix
deployed off a release tag)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from deploy_lineage import decide
finally:
    sys.path.pop(0)

LIVE, MAIN, HOTFIX_OFF_TAG = "a" * 40, "b" * 40, "c" * 40
HISTORY = {(LIVE, MAIN)}  # main contains the live release; the hotfix branch does not


def ask(live, head, **kw):
    return decide(
        live,
        head,
        known=lambda c: c in {LIVE, MAIN, HOTFIX_OFF_TAG},
        contains=lambda a, b: (a, b) in HISTORY,
        **kw,
    )


def test_a_candidate_that_contains_the_running_release_deploys():
    assert ask(LIVE, MAIN)[0] is True


def test_a_candidate_that_would_take_the_running_release_back_is_refused():
    allowed, said = ask(LIVE, HOTFIX_OFF_TAG)
    assert allowed is False and said.startswith("[deploy.lineage]") and LIVE[:12] in said


def test_a_rollback_goes_back_on_purpose():
    assert ask(LIVE, HOTFIX_OFF_TAG, rollback=True)[0] is True


def test_an_unstamped_or_unknown_running_release_needs_its_reason_named():
    assert ask("", MAIN)[0] is False
    assert ask("d" * 40, MAIN)[0] is False  # rewritten away
    allowed, said = ask("d" * 40, MAIN, override="first deploy after the history rewrite")
    assert allowed is True and "history rewrite" in said
    assert ask("d" * 40, MAIN, override="   ")[0] is False


def test_a_running_release_from_before_a_history_rewrite_is_said_so():
    allowed, said = decide(
        LIVE,
        MAIN,
        known=lambda c: True,
        contains=lambda a, b: False,
        reachable=lambda c: False,
    )
    assert allowed is False and "history rewrite" in said and "KNORIA_LINEAGE_OVERRIDE" in said
