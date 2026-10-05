"""The translator Lambda: Ontop's SQL, and beside it the head of its reformulation (the
answer variables, the CONSTRUCT over the native columns, the NATIVE node), Ontop's own
mapping of the SQL's columns to the SPARQL's variables."""

import io

from knoria_api.workers import ontop_translator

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
