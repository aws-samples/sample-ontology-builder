"""A runner has its writer look at a question back again only where it is told to
(QuestionRunner.second_look): the reading itself is core.query.second_look's."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_lean_runner import EVERY, SNAPSHOT, answered, world

from application.questions import question_runner as running


@pytest.mark.parametrize("looks", [True, False])
def test_the_runner_s_own_choice_is_what_the_answer_is_asked_with(monkeypatch, looks):
    runner, *_ = world(lambda *_a, **_k: None)
    runner.second_look = looks
    heard = []

    def answer(_text, _known, **options):
        heard.append(options["look_again"])
        return answered(EVERY[0])

    monkeypatch.setattr(running, "answer", answer)
    assert runner.ask("p", "q", SNAPSHOT).status == "answered"
    assert heard == [looks]
