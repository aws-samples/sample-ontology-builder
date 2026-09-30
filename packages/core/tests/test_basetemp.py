"""Every run has a temporary directory no other run shares (the root conftest)."""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).parents[3] / "conftest.py"
_spec = importlib.util.spec_from_file_location("knoria_root_conftest", _ROOT)
assert _spec and _spec.loader
conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conftest)


def test_this_run_s_temporary_directory_is_its_own(tmp_path_factory, request):
    if getattr(request.config, "_knoria_basetemp", None) is None:
        pytest.skip("this run was given --basetemp")
    base = tmp_path_factory.getbasetemp()
    assert base.name.startswith(f"knoria-pytest-{os.getpid()}-")


def test_two_runs_are_given_two_directories_and_a_run_given_one_keeps_it(tmp_path):
    first, second = (SimpleNamespace(option=SimpleNamespace(basetemp=None)) for _ in range(2))
    made = [conftest.own_basetemp(first), conftest.own_basetemp(second)]
    try:
        assert made[0] != made[1] and all(Path(m).is_dir() for m in made)
        assert (first.option.basetemp, second.option.basetemp) == tuple(made)
        given = SimpleNamespace(option=SimpleNamespace(basetemp=str(tmp_path)))
        assert conftest.own_basetemp(given) is None
        assert given.option.basetemp == str(tmp_path)
    finally:
        for m in made:
            os.rmdir(m)
