"""The plan compiler beside phase 1, as the deployment's settings turn it on."""

import json
import logging
import sys
from pathlib import Path

import pytest

from knoria_api.settings import Settings
from knoria_core.query.plan.shadow import OFF, PlanUse

sys.path.insert(0, str(Path(__file__).parent))
from test_replay import evaluated, project_id  # noqa: F401 (a fixture)


@pytest.fixture
def settings() -> Settings:
    return Settings(auth_mode="dev", plan_shadow=True, plan_shapes="single")


def test_the_runner_answers_with_the_plan_as_the_settings_say(app, project_id, caplog):  # noqa: F811
    runner = app.state.question_runner
    assert runner.plan == PlanUse(shadow=True, shapes=frozenset({"single"}))
    with caplog.at_level(logging.INFO, logger="knoria_core.query.plan.shadow"):
        [case] = evaluated(app, project_id)["cases"]
    assert case["status"] == "answered"
    lines = [
        json.loads(r.getMessage().removeprefix("plan.shadow "))
        for r in caplog.records
        if r.getMessage().startswith("plan.shadow ")
    ]
    assert lines and all(line["ran"] == "plan" for line in lines)


def test_the_plan_is_off_by_default():
    assert Settings(auth_mode="dev").plan == OFF
