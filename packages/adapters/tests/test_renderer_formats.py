"""The renderer Lambda ships without core: its copy of the Office formats is the one the
worker means (core.documents.rendering), or a conversion is asked of a form it lacks."""

import importlib.util
import sys
from pathlib import Path

from core.documents.rendering import MODERN_TYPES, OFFICE_TYPES

RENDERER = Path(__file__).resolve().parents[2] / "apps" / "document-renderer"


def renderer_module(name: str):
    sys.path.insert(0, str(RENDERER))
    try:
        spec = importlib.util.spec_from_file_location(f"renderer_{name}", RENDERER / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(RENDERER))


def test_the_renderers_formats_are_the_workers():
    handler = renderer_module("handler")
    # Its old formats and their modern forms: the worker's, the tuple's order its own.
    assert {old: (suffix, media) for old, (media, suffix) in MODERN_TYPES.items()} == handler.MODERN
    convert = renderer_module("convert")
    source = (RENDERER / "convert.py").read_text() + (RENDERER / "handler.py").read_text()
    # Every Office suffix the worker renders is one the renderer converts.
    for suffix in OFFICE_TYPES.values():
        assert f'"{suffix}"' in source
    assert convert.MAX_BYTES > 0
