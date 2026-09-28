import pytest
from pydantic import ValidationError

from knoria_api.settings import Settings


def test_cognito_mode_requires_its_configuration(monkeypatch):
    for name in ("REGION", "USER_POOL_ID", "CLIENT_ID"):
        monkeypatch.delenv(f"KNORIA_COGNITO_{name}", raising=False)
    monkeypatch.delenv("KNORIA_AUTH_MODE", raising=False)

    with pytest.raises(ValidationError, match="cognito_user_pool_id"):
        Settings()


def test_dev_mode_needs_no_cognito():
    assert Settings(auth_mode="dev").auth_mode == "dev"


def test_a_trusted_role_is_admitted_for_one_project(monkeypatch):
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv(
        "KNORIA_TRUSTED_ROLES", "arn:aws:iam::1:role/a=project-a, arn:aws:iam::2:role/b=project-b"
    )
    assert Settings().trusted_roles == {
        "arn:aws:iam::1:role/a": "project-a",
        "arn:aws:iam::2:role/b": "project-b",
    }
    # A role named without its project admits none.
    monkeypatch.setenv("KNORIA_TRUSTED_ROLES", "arn:aws:iam::1:role/a")
    with pytest.raises(ValueError):
        Settings()


def test_the_plan_refuses_a_question_over_the_scan_limit_the_answer_path_stops_it_at():
    from knoria_core.query.plan import QUESTION_SCAN_BUDGET_BYTES

    assert Settings(auth_mode="dev").question_scan_limit_bytes == QUESTION_SCAN_BUDGET_BYTES
