"""The runner as it is deployed looks at a question back again unless the deployment says not to
(settings.second_look, core.query.second_look): the setting reaches the runner that answers."""

import pytest

from adapters.execution.deployed_runner import deployed_runner
from application.settings import Settings


@pytest.mark.parametrize(("said", "looks"), [(None, True), ("1", True), ("0", False)])
def test_the_deployed_runner_looks_again_as_its_setting_says(monkeypatch, said, looks):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.delenv("KNORIA_SECOND_LOOK", raising=False)
    if said is not None:
        monkeypatch.setenv("KNORIA_SECOND_LOOK", said)
    runner = deployed_runner(
        Settings(auth_mode="dev", table_name="t", artifact_bucket="b"),
        query_factory=lambda *_: None,
        scoped_query=None,
        start_part=None,
        project_open=lambda _: True,
    )
    assert runner.second_look is looks
