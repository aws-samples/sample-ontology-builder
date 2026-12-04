"""The Ontop path sends Ontop a column nothing requires under OPTIONAL
(core/query/unrequired_properties.py), and the answer's source is the SPARQL sent."""

import sys
from datetime import date
from pathlib import Path

from application.questions.paths import sparql_path

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_unrequired_properties import ID, NOTE, SNAPSHOT, STATE


def _sent(sparql: str) -> tuple[list[str], str]:
    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": sparql}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    translated: list[str] = []

    def translate(*args):
        translated.append(args[2])
        return {"error": "stopped here"}

    got = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=translate,
        run_sql=lambda _: lambda *_: None,
    )("사례와 메모", SNAPSHOT)
    return translated, got.source


def test_a_column_only_shown_is_sent_under_optional_and_a_required_one_as_written():
    shown = f"SELECT ?id ?n WHERE {{ ?c {ID} ?id ; {NOTE} ?n }}"
    [sent], source = _sent(shown)
    assert f"OPTIONAL {{ ?c {NOTE} ?n }}" in sent and source == sent
    required = f'SELECT ?id ?s WHERE {{ ?c {ID} ?id ; {STATE} ?s FILTER(?s = "open") }}'
    assert _sent(required)[0] == [required]
