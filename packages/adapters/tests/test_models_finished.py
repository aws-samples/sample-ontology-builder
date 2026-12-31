"""Every model is whole once its module is read. One that names a model written after it is made at
its first use where nothing finishes it, and two threads that both use it first break it: a part of
a question, read beside the others in a process just started, failed so (2026-12-31)."""

import importlib
import pkgutil
from collections.abc import Iterator

from pydantic import BaseModel

import adapters
import application
import core


def _all(of: type[BaseModel]) -> Iterator[type[BaseModel]]:
    for one in of.__subclasses__():
        yield one
        yield from _all(one)


def test_no_model_is_left_to_its_first_use():
    for package in (core, application, adapters):
        for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            if ".tests" not in module.name:
                importlib.import_module(module.name)
    ours = {
        m
        for m in _all(BaseModel)
        if m.__module__.split(".")[0] in ("core", "application", "adapters")
    }
    late = {f"{m.__module__}.{m.__name__}" for m in ours if not m.__pydantic_complete__}
    assert len(ours) > 500 and late == set()
