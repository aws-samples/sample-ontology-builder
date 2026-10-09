"""The models a question may be answered with are one list: the deployment's (infra
main.ts, granted to the answer path) and the local default (Settings), Claude alone, each
named for the composer."""

import re
from pathlib import Path

from application.questions.question_models import KNOWN, claude_only, picked
from application.settings import QUESTION_MODELS, Settings

MAIN = Path(__file__).parents[3] / "packages/infra/main.ts"


def _deployed() -> tuple[str, list[str]]:
    source = MAIN.read_text(encoding="utf-8")
    default = re.search(r"llmModelId: '([^']+)'", source)
    listed = re.search(r"questionModels: \[([^\]]*)\]", source)
    assert default and listed
    return default.group(1), re.findall(r"'([^']+)'", listed.group(1))


def test_the_deployment_lists_the_models_the_settings_do_the_default_first():
    default, listed = _deployed()
    assert default == Settings(auth_mode="dev").llm_model_id == QUESTION_MODELS[0]
    assert tuple(listed) == QUESTION_MODELS
    assert claude_only(listed) == QUESTION_MODELS
    assert set(QUESTION_MODELS) <= set(KNOWN)  # each shown by its name, not its id


def test_a_model_not_listed_or_none_asked_is_the_default():
    choices = ("a.anthropic.claude-x", "a.anthropic.claude-y")
    assert picked(choices, None).model_id == "a.anthropic.claude-x"
    assert picked(choices, "a.anthropic.claude-y").model_id == "a.anthropic.claude-y"
    assert not picked(choices, "a.anthropic.claude-y").fell_back
    other = picked(choices, "vendor.other-1")
    assert (other.model_id, other.fell_back) == ("a.anthropic.claude-x", True)
