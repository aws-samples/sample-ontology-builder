"""pytest plugin: record every (knowledge, spec) the tests compile, for build.py.

uv run pytest -p tests.golden.capture ...   (see build.py)
"""

import json
import os

import knoria_core.query.compiler as compile_module

_OUT = os.environ.get("KNORIA_GOLDEN_CAPTURE", "/tmp/knoria-golden-capture.jsonl")
_real = compile_module.compile_spec


def _recording(snapshot, spec, *args, **kwargs):
    with open(_OUT, "a", encoding="utf-8") as out:
        out.write(
            json.dumps(
                {
                    "snapshot": snapshot.model_dump(mode="json"),
                    "spec": spec.model_dump(mode="json"),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    return _real(snapshot, spec, *args, **kwargs)


compile_module.compile_spec = _recording
