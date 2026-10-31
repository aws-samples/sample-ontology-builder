"""The local query worker is explicit and cannot replace a running/deployed backend."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from application.settings import Settings
from knoria_answerer import local, main


@pytest.fixture
def unstarted_runtime(monkeypatch):
    main.services.cache_clear()
    main.agent_services.cache_clear()
    monkeypatch.setattr(main, "_backend_factory", main.agent_backend)
    monkeypatch.setattr(main, "get_settings", lambda: Settings(auth_mode="dev"))
    yield
    main.agent_services.cache_clear()
    main.services.cache_clear()


def test_local_factory_is_installed_before_the_first_request_and_built_once(unstarted_runtime):
    api = FastAPI()
    made = []

    def factory(settings):
        made.append(settings)
        return api

    main.configure_local_backend(factory)
    assert made == []
    assert main.services().api is api
    assert main.services().api is api
    assert len(made) == 1


def test_local_factory_cannot_replace_an_already_initialized_runtime(unstarted_runtime):
    main.configure_local_backend(lambda _: FastAPI())
    previous = main.services()
    with pytest.raises(RuntimeError, match="after startup"):
        main.configure_local_backend(lambda _: FastAPI())
    assert main.services() is previous


def test_local_factory_is_refused_with_production_authentication(unstarted_runtime, monkeypatch):
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(auth_mode="cognito"))
    with pytest.raises(ValueError, match="dev authentication"):
        main.configure_local_backend(lambda _: pytest.fail("local backend started"))
    assert main._backend_factory is main.agent_backend


@pytest.mark.parametrize(
    ("auth", "worker"), [("cognito", ""), ("cognito", "worker"), ("dev", "worker")]
)
def test_local_planning_cannot_silently_use_a_deployed_question_worker(auth, worker, monkeypatch):
    monkeypatch.setattr(local, "create_app", lambda **_: pytest.fail("app constructed"))
    with pytest.raises(ValueError, match="Local query planning"):
        local.backend(SimpleNamespace(auth_mode=auth, question_function_name=worker))
