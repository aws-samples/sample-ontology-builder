"""Every store class's annotations can be read: a class that defines a method `list`
makes a bare `list[...]` in its own annotations name that method, and reading them
(anything that introspects the class, on Python 3.14's lazy annotations) raises."""

import importlib
import inspect
import pkgutil

import pytest

import knoria_api

STORES = [
    importlib.import_module(f"knoria_api.{m.name}")
    for m in pkgutil.iter_modules(knoria_api.__path__)
    if m.name.endswith("_store")
]
CLASSES = [
    c
    for module in STORES
    for _, c in inspect.getmembers(module, inspect.isclass)
    if c.__module__ == module.__name__
]


@pytest.mark.parametrize("cls", CLASSES, ids=[f"{c.__module__}.{c.__name__}" for c in CLASSES])
def test_a_store_class_s_annotations_are_read(cls):
    inspect.get_annotations(cls)
    for member in vars(cls).values():
        if inspect.isfunction(member):
            inspect.get_annotations(member)
