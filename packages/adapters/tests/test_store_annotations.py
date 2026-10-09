"""Every store class's annotations can be read: a class that defines a method `list`
makes a bare `list[...]` in its own annotations name that method, and reading them
(anything that introspects the class, on Python 3.14's lazy annotations) raises."""

import importlib
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from code_paths import module, sources

# Every *_store module, wherever it lives (knoria_api, application, adapters).
STORES = [
    importlib.import_module(module(where))
    for _, where in sources()
    if where.removesuffix(".py").endswith("_store")
]
CLASSES = [
    c
    for module in STORES
    for _, c in inspect.getmembers(module, inspect.isclass)
    if c.__module__ == module.__name__
]


def test_the_stores_were_found():
    assert len(STORES) >= 8 and len(CLASSES) >= 59  # as many as before any moved


@pytest.mark.parametrize("cls", CLASSES, ids=[f"{c.__module__}.{c.__name__}" for c in CLASSES])
def test_a_store_class_s_annotations_are_read(cls):
    inspect.get_annotations(cls)
    for member in vars(cls).values():
        if inspect.isfunction(member):
            inspect.get_annotations(member)
