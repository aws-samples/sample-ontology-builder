"""The translator Lambda: Ontop's SQL, and beside it the head of its reformulation (the
answer variables, the CONSTRUCT over the native columns, the NATIVE node), Ontop's own
mapping of the SQL's columns to the SPARQL's variables."""

import io

from knoria_worker import ontop_translator

HEAD = "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, n]"
SQL = 'SELECT r1."t" AS "t1", COUNT(*) AS "n" FROM "dw"."users" r1 GROUP BY r1."t"'


def test_the_sql_comes_back_with_the_head_that_maps_its_columns(monkeypatch):
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop")
    monkeypatch.setattr(
        ontop_translator,
        "urlopen",
        lambda request, timeout: io.BytesIO(f"{HEAD}\n{SQL}\n".encode()),
    )
    got = ontop_translator.handler({"sparql": "SELECT ...", "project_id": "p"}, None)
    assert got == {"sql": SQL, "head": HEAD}


def test_ontop_is_given_the_time_its_caller_says_else_fifty_seconds(monkeypatch):
    """N-review fix 9: a translation within the caller's time (lambda_translator)."""
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop")
    given: list[float] = []

    def opened(request, timeout):
        given.append(timeout)
        return io.BytesIO(f"{HEAD}\n{SQL}\n".encode())

    monkeypatch.setattr(ontop_translator, "urlopen", opened)
    ontop_translator.handler({"sparql": "S", "project_id": "p", "timeout_s": 12}, None)
    ontop_translator.handler({"sparql": "S", "project_id": "p"}, None)
    assert given == [12.0, 50.0]
