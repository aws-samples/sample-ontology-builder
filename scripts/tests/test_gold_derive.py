"""Gold derivation costs what its models charge, and stops before it passes its ceiling:
each call is priced from the usage Bedrock reports (cache writes and reads apart), the
next is asked only while the spend so far and what that writer's call has cost stay
under `--max-usd`, and the catalog is a cache point so the questions after the first
read it rather than write it again."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import gold_derive
finally:
    sys.path.pop(0)

SONNET, OPUS = gold_derive.MODEL_A, gold_derive.MODEL_B


def usage(fresh=0, written=0, read=0, out=0):
    return {
        "inputTokens": fresh,
        "cacheWriteInputTokens": written,
        "cacheReadInputTokens": read,
        "outputTokens": out,
    }


def test_a_call_is_priced_from_its_usage_cache_writes_and_reads_apart():
    per_million = gold_derive.price_of(SONNET)
    assert per_million is not None
    cost = gold_derive.priced(SONNET, usage(fresh=1_000_000, out=1_000_000))
    assert cost == pytest.approx(per_million.input + per_million.output)
    written = gold_derive.priced(SONNET, usage(written=1_000_000))
    read = gold_derive.priced(SONNET, usage(read=1_000_000))
    # The table's own write and read prices (the 5.5 models' read is not a tenth of input).
    assert written == pytest.approx(per_million.write)
    assert read == pytest.approx(per_million.read)
    assert written > per_million.input > read


def test_a_model_with_no_price_is_refused_before_any_call():
    with pytest.raises(SystemExit, match="no price"):
        gold_derive.Meter(1.0).estimate("some.other-model", "x" * 10)


class Client:
    """Bedrock: answers every question with one SQL, the first call of each model
    writing the cached catalog, the later ones reading it."""

    def __init__(self):
        self.requests = []
        self.seen = set()

    def converse(self, **request):
        self.requests.append(request)
        model = request["modelId"]
        first = model not in self.seen
        self.seen.add(model)
        spent = usage(fresh=200, written=100_000 if first else 0, read=0 if first else 100_000)
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"input": {"answerable": True, "sql": "SELECT 1"}}}]
                }
            },
            # As Bedrock reports it: a total and cache details beside the counts.
            "usage": {
                **spent,
                "outputTokens": 500,
                "totalTokens": 1,
                "cacheDetails": [{"inputTokens": 1, "ttl": "5m"}],
            },
        }


def derive(tmp_path, monkeypatch, cases, max_usd, **more):
    from core.knowledge.model import KnowledgeSnapshot

    client = Client()
    monkeypatch.setattr(gold_derive, "_client", lambda: client)
    snapshot = tmp_path / "s.json"
    snapshot.write_text(
        KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at="2026-07-01T00:00:00Z",
            analysis_runs=[],
            tables=[],
            joins=[],
            code_domains=[],
            concepts=[],
            metrics=[],
        ).model_dump_json()
    )
    questions = tmp_path / "q.jsonl"
    questions.write_text(
        "".join(json.dumps({"id": f"q{i}", "question": f"질문 {i}"}) + "\n" for i in range(cases))
    )
    args = SimpleNamespace(
        snapshot=str(snapshot),
        cases=str(questions),
        out=str(tmp_path / "out"),
        model_a=SONNET,
        model_b=OPUS,
        limit=None,
        ids=None,
        no_samples=True,
        today="2026-07-30",
        max_usd=max_usd,
        only_writer=None,
        keep=None,
    )
    args.__dict__.update(more)
    code = gold_derive.derive(args)
    lines = (tmp_path / "out" / "derived.jsonl").read_text().splitlines()
    return code, [json.loads(line) for line in lines], client


def test_the_catalog_is_a_cache_point_and_every_call_is_priced(tmp_path, monkeypatch):
    code, lines, client = derive(tmp_path, monkeypatch, 3, 100.0)
    assert code == 0 and [line["id"] for line in lines] == ["q0", "q1", "q2"]
    assert all({"cachePoint": {"type": "default"}} in r["system"] for r in client.requests)
    # Opus takes no forced tool: both writers are asked to call it, alike.
    assert {r["toolConfig"]["toolChoice"]["auto"] == {} for r in client.requests} == {True}
    # The first question writes each writer's cache; the later ones read it for less.
    first, later = lines[0]["a"]["usd"], lines[1]["a"]["usd"]
    assert first > later > 0


def test_derivation_stops_before_the_call_that_could_pass_the_ceiling(tmp_path, monkeypatch):
    _, lines, _ = derive(tmp_path, monkeypatch, 3, 100.0)
    spent = [line["a"]["usd"] + line["b"]["usd"] for line in lines]
    # A ceiling the first question fits under, and not a second at the first's price.
    ceiling = spent[0] + spent[1] / 2
    code, stopped, _ = derive(tmp_path, monkeypatch, 3, ceiling)
    assert code == 2 and [line["id"] for line in stopped] == ["q0"]
    assert sum(line["a"]["usd"] + line["b"]["usd"] for line in stopped) <= ceiling


def test_one_writer_alone_is_asked_again_and_the_other_s_gold_kept_from_the_same_prompt(
    tmp_path, monkeypatch
):
    """A fix to writer A's prompt asks A alone: B's golds come from the earlier run, only
    where B was asked with the prompt it would be asked with now."""
    _, first, _ = derive(tmp_path, monkeypatch, 2, 100.0)
    keep = tmp_path / "earlier.jsonl"
    keep.write_text("".join(json.dumps(line) + "\n" for line in first))
    code, again, client = derive(tmp_path, monkeypatch, 2, 100.0, only_writer="A", keep=str(keep))
    assert code == 0 and {r["modelId"] for r in client.requests} == {SONNET}
    assert [line["b"] for line in again] == [line["b"] for line in first]
    stale = [{**line, "b": {**line["b"], "prompt": "another"}} for line in first]
    keep.write_text("".join(json.dumps(line) + "\n" for line in stale))
    with pytest.raises(SystemExit, match="no B gold of this prompt for q0, q1"):
        derive(tmp_path, monkeypatch, 2, 100.0, only_writer="A", keep=str(keep))


def test_agree_bounds_every_query_and_lists_a_builder_gold_the_two_blind_ones_contradict(
    tmp_path, monkeypatch
):
    """Two golds with the same result are a gold; two that differ go to review; the
    builder's gold beside an agreed one is checked, and one with another result listed."""
    import types

    import duckdb
    import sqlglot

    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw; CREATE TABLE dw.t (k VARCHAR, n BIGINT)")
    db.executemany("INSERT INTO dw.t VALUES (?, ?)", [("a", 1), ("b", 2), ("b", 3)])
    asked = []

    def invoke(_function, payload):
        asked.append(payload["max_scanned_bytes"])
        [duck] = sqlglot.transpile(payload["sql"], read="trino", write="duckdb")
        found = db.sql(duck)
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        return {"columns": [c[0] for c in found.description], "rows": rows, "scanned_bytes": 0}

    ops = types.SimpleNamespace(
        deployed_function=lambda _: "worker", invoke=invoke, load_deployed_settings=lambda: None
    )
    monkeypatch.setitem(sys.modules, "knoria_ops", ops)
    total, by_key = "SELECT sum(n) FROM dw.t", "SELECT k, sum(n) FROM dw.t GROUP BY 1"

    def written(sql):
        return {"answerable": True, "sql": sql, "model": "m", "prompt": "p", "assumptions": ""}

    derived = tmp_path / "derived.jsonl"
    derived.write_text(
        "".join(
            json.dumps(
                {"id": i, "question": i, "today": "2026-07-30", "a": written(a), "b": written(b)}
            )
            + "\n"
            for i, a, b in [
                ("same", total, "SELECT sum(n) AS s FROM dw.t"),
                ("apart", by_key, "SELECT k, count(*) FROM dw.t GROUP BY 1"),
                # A holds a column beside B's: the same result read either way round.
                ("beside", "SELECT k, upper(k), sum(n) FROM dw.t GROUP BY 1, 2", by_key),
            ]
        )
    )
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"id": "same", "gold_sql": "SELECT max(n) FROM dw.t"}) + "\n")
    args = SimpleNamespace(
        derived=str(derived),
        project="p",
        source="s",
        out=str(tmp_path / "agreed"),
        cases=str(cases),
        max_scanned_gib=2.0,
        snapshot=None,
    )
    assert gold_derive.agree(args) == 0
    out = tmp_path / "agreed"
    read = lambda name: [json.loads(x) for x in (out / name).read_text().splitlines()]  # noqa: E731
    assert [(g["id"], g["gold_by"]) for g in read("gold.jsonl")] == [
        ("same", "derived:2-blind"),
        ("beside", "derived:2-blind"),
    ]
    assert [r["id"] for r in read("review.jsonl")] == ["apart"]
    [builder] = read("builder.jsonl")
    assert (builder["id"], builder["agrees"]) == ("same", False) and builder["why"]
    assert set(asked) == {2 * 1024**3}


def test_a_gold_without_the_rules_no_person_confirmed_leaves_out_each_condition_on_them():
    """Writer B is told only the rules a person confirmed: A's gold without the others
    says whether those rules alone set the two apart."""
    sql = (
        "SELECT k, count(DISTINCT u) FROM dw.t AS t"
        " WHERE (t.flag IS NULL OR t.flag <> 'Y') AND t.day = '2026-07-29'"
        " AND NOT EXISTS (SELECT 1 FROM dw.x AS x0 WHERE x0.u = t.u AND x0.flag = 'Y')"
        " GROUP BY 1"
    )
    assert gold_derive.unruled(sql, {"flag"}) == (
        "SELECT k, COUNT(DISTINCT u) FROM dw.t AS t WHERE t.day = '2026-07-29' GROUP BY 1"
    )
    assert gold_derive.unruled("SELECT sum(n) FROM dw.t WHERE flag <> 'Y'", {"flag"}) == (
        "SELECT SUM(n) FROM dw.t"
    )
    assert gold_derive.unruled("SELECT sum(n) FROM dw.t WHERE day = '1'", {"flag"}) is None


def test_resolve_writes_each_case_s_gold_with_its_independence_and_a_rule_free_twin(
    tmp_path, monkeypatch
):
    """Agreed golds are derived:2-blind; a ruling takes A's, B's, the builder's or its
    own SQL (run once, and said to equal A or B or neither) as reviewer:<name>; a case
    ruled on an unconfirmed rule has B's SQL in the rule-free file."""
    import types

    import duckdb
    import sqlglot

    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw; CREATE TABLE dw.t (k VARCHAR, n BIGINT, flag VARCHAR)")
    db.executemany("INSERT INTO dw.t VALUES (?, ?, ?)", [("a", 1, None), ("b", 2, "Y")])

    def invoke(_function, payload):
        [duck] = sqlglot.transpile(payload["sql"], read="trino", write="duckdb")
        try:
            found = db.sql(duck)
        except duckdb.Error as error:
            return {"failed": str(error)}
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        return {"columns": [c[0] for c in found.description], "rows": rows, "scanned_bytes": 0}

    ops = types.SimpleNamespace(
        deployed_function=lambda _: "worker", invoke=invoke, load_deployed_settings=lambda: None
    )
    monkeypatch.setitem(sys.modules, "knoria_ops", ops)
    ruled = "SELECT sum(n) FROM dw.t WHERE flag IS NULL OR flag <> 'Y'"

    def write(path, rows):
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return str(path)

    def pair(i, a, b):
        return {"id": i, "question": i, "a": {"sql": a}, "b": {"sql": b}}

    agreed = tmp_path / "agreed"
    agreed.mkdir()
    write(
        agreed / "gold.jsonl",
        [
            {"id": "same", "gold_sql": "SELECT 1", "notes": "A/B agree"},
            {"id": "over", "gold_sql": "SELECT 2", "notes": "A/B agree"},
        ],
    )
    args = SimpleNamespace(
        derived=write(
            tmp_path / "d.jsonl",
            [
                pair("rule", ruled, "SELECT sum(n) FROM dw.t"),
                pair("own", "SELECT sum(n) FROM dw.t", "SELECT count(*) FROM dw.t"),
            ],
        ),
        agreed=str(agreed),
        cases=write(
            tmp_path / "c.jsonl",
            [{"id": i, "question": i, "tags": ["t"]} for i in ("same", "rule", "own", "left")]
            + [{"id": "over", "question": "over", "gold_sql": "SELECT max(n) FROM dw.t"}],
        ),
        rulings=write(
            tmp_path / "r.jsonl",
            [
                {"id": "rule", "take": "A", "reason": "the rule stands", "rule_only": True},
                {
                    "id": "own",
                    "take": "sql",
                    "sql": "SELECT max(n) + 1 FROM dw.t",
                    "reason": "D2",
                    "keys": [["k", "name"]],
                },
                {"id": "over", "take": "builder", "reason": "the agreed gold is ruled out"},
            ],
        ),
        reviewer="rev",
        project="p",
        source="s",
        out=str(tmp_path / "out"),
        max_scanned_gib=1.0,
    )
    assert gold_derive.resolve(args) == 1  # "left" is neither agreed nor ruled
    out = tmp_path / "out"
    gold = {g["id"]: g for g in map(json.loads, (out / "gold.jsonl").read_text().splitlines())}
    assert {i: g["gold_by"] for i, g in gold.items()} == {
        "same": "derived:2-blind",
        "rule": "reviewer:rev",
        "own": "reviewer:rev",
        "over": "reviewer:rev",
    }
    assert gold["over"]["gold_sql"] == "SELECT max(n) FROM dw.t"
    assert gold["rule"]["gold_sql"] == ruled and gold["rule"]["tags"] == ["t"]
    assert gold["own"]["notes"].endswith("(written by the reviewer; equals A)")
    assert gold["own"]["key_alternatives"] == [["k", "name"]]
    twin = {
        g["id"]: g for g in map(json.loads, (out / "gold-norule.jsonl").read_text().splitlines())
    }
    assert twin["rule"]["gold_sql"] == "SELECT sum(n) FROM dw.t"
    assert twin["own"]["gold_sql"] == gold["own"]["gold_sql"]


def test_rescore_reads_a_stored_report_again_against_a_gold_file_by_its_keys(tmp_path, monkeypatch):
    import types

    import duckdb
    import sqlglot

    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw; CREATE TABLE dw.g (id BIGINT, name VARCHAR, n BIGINT)")
    db.executemany("INSERT INTO dw.g VALUES (?, ?, ?)", [(1, "Alpha", 10), (2, "Beta", 20)])

    def invoke(_function, payload):
        [duck] = sqlglot.transpile(payload["sql"], read="trino", write="duckdb")
        found = db.sql(duck)
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        types_ = [str(t).lower() for t in found.types]
        return {
            "columns": [c[0] for c in found.description],
            "rows": rows,
            "types": types_,
            "scanned_bytes": 0,
        }

    ops = types.SimpleNamespace(
        deployed_function=lambda _: "worker", invoke=invoke, load_deployed_settings=lambda: None
    )
    monkeypatch.setitem(sys.modules, "knoria_ops", ops)
    by_name = "SELECT name, sum(n) FROM dw.g GROUP BY 1"
    report = {
        "cases": [
            {
                "id": "c",
                "status": "answered",
                "sql": by_name,
                "match_v2": False,
                "gold_by": "",
                "direct": {"status": "answered", "sql": "SELECT 1", "match_v2": True},
            },
            {"id": "other", "status": "answered", "sql": by_name, "match_v2": False},
        ]
    }
    (tmp_path / "r.json").write_text(json.dumps(report))
    gold = {
        "id": "c",
        "gold_sql": "SELECT id, name, sum(n) AS n FROM dw.g GROUP BY 1, 2",
        "gold_by": "reviewer:rev",
        "key_alternatives": [["id", "name"]],
    }
    (tmp_path / "g.jsonl").write_text(json.dumps(gold) + "\n")
    args = SimpleNamespace(
        report=str(tmp_path / "r.json"),
        cases=str(tmp_path / "g.jsonl"),
        ids=None,
        project="p",
        source="s",
        out=str(tmp_path / "o.json"),
        max_scanned_gib=1.0,
    )
    assert gold_derive.rescore(args) == 0
    out = json.loads((tmp_path / "o.json").read_text())
    [c, other] = out["cases"]
    assert (c["match_v2"], c["direct"]["match_v2"], c["gold_by"]) == (True, False, "reviewer:rev")
    assert other["match_v2"] is False and out["rescored"] == ["c"]


def test_a_gold_whose_figure_is_one_value_on_every_row_is_flagged_before_it_is_written(
    tmp_path, monkeypatch
):
    """A day spine joined as text matches no row: every cell 0. Two writers agreeing on
    it go to review; a ruling on it is refused unless it says why the figure stands."""
    import types

    import duckdb
    import sqlglot

    from core.analysis.athena import QueryResult

    def result(rows, types_=()):
        return QueryResult(["d", "n"], rows, 0, types=types_)

    days = [[f"2026-06-{d:02}", "0"] for d in range(10, 16)]
    assert gold_derive.constant_figures(result(days, ("varchar", "bigint"))) == [
        "n: 0 on all 6 rows"
    ]
    assert gold_derive.constant_figures(result([[d, None] for d, _ in days])) == [
        "n: NULL on all 6 rows"
    ]
    assert gold_derive.constant_figures(result([])) == ["no rows"]
    assert gold_derive.constant_figures(result(days[:4])) == []  # too few to say
    # The day column holds one value on every row of a one-day question: text, no figure.
    assert gold_derive.constant_figures(result([["2026-06-10", str(n)] for n in range(6)])) == []

    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw; CREATE TABLE dw.t (d VARCHAR, n BIGINT)")
    db.executemany("INSERT INTO dw.t VALUES (?, ?)", [(d, 0) for d, _ in days])

    def invoke(_function, payload):
        [duck] = sqlglot.transpile(payload["sql"], read="trino", write="duckdb")
        found = db.sql(duck)
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        return {"columns": [c[0] for c in found.description], "rows": rows, "scanned_bytes": 0}

    monkeypatch.setitem(
        sys.modules,
        "knoria_ops",
        types.SimpleNamespace(
            deployed_function=lambda _: "worker", invoke=invoke, load_deployed_settings=lambda: None
        ),
    )
    zeros = "SELECT d, sum(n) FROM dw.t GROUP BY 1"
    derived = tmp_path / "derived.jsonl"
    pair = {"id": "z", "question": "z", "today": "2026-07-30"}
    both = {"answerable": True, "sql": zeros, "model": "m", "prompt": "p", "assumptions": ""}
    derived.write_text(json.dumps({**pair, "a": both, "b": both}) + "\n")
    agreed = tmp_path / "agreed"
    args = SimpleNamespace(
        derived=str(derived), project="p", source="s", out=str(agreed), cases=None,
        max_scanned_gib=1.0, snapshot=None,
    )  # fmt: skip
    assert gold_derive.agree(args) == 0
    assert (agreed / "gold.jsonl").read_text() == ""
    [review] = map(json.loads, (agreed / "review.jsonl").read_text().splitlines())
    assert review["why"].startswith("constant figure: ")

    def resolved(ruling):
        (tmp_path / "r.jsonl").write_text(json.dumps(ruling) + "\n")
        (tmp_path / "c.jsonl").write_text(json.dumps({"id": "z", "question": "z"}) + "\n")
        out = tmp_path / "out"
        code = gold_derive.resolve(
            SimpleNamespace(
                derived=str(derived), agreed=str(agreed), cases=str(tmp_path / "c.jsonl"),
                rulings=str(tmp_path / "r.jsonl"), reviewer="rev", project="p", source="s",
                out=str(out), max_scanned_gib=1.0,
            )
        )  # fmt: skip
        return code, (out / "gold.jsonl").read_text()

    assert resolved({"id": "z", "take": "A", "reason": "ok"}) == (1, "")
    code, written = resolved(
        {"id": "z", "take": "A", "reason": "ok", "constant": "no sales on those days"}
    )
    assert code == 0 and "ruled to stand: no sales on those days" in written
