"""A question whose answer the screen cut: answered by the product's own paths over a database,
kept as the product keeps it, and its whole result made by the run that makes it. What the tests of
application/questions/full_result.py share."""

import csv
import io
import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from trino_duckdb import to_duckdb

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.projects.source_store import InMemorySourceRepository, Source
from application.questions import full_result
from application.questions.full_result import FullResults, InMemoryFullResultFiles
from application.questions.question_runner import QuestionRunner
from application.questions.question_starters import full_result_event
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    Question,
    read_stored,
    stored_json,
)
from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    ValueLabel,
)
from core.knowledge.ontop_rows import relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.answer import answer
from core.query.csv_cells import BOM, holds_numbers, line
from core.query.direct import WrittenSql
from core.query.engines import ReplayEngine
from core.query.firewall import EVERYTHING
from core.query.spec import Dimension, Measure, QuerySpec

DAY = date(2026, 1, 1)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
ORDERS, SHOPS = "shop.orders", "shop.shops"
ROWS = 1500
# What a spreadsheet, or a file of commas, would spoil: every fourth row or so has one.
MEMOS = ["plain", "a, b", "first\nsecond", 'say "hi"', "=1+1", "-5", "", None, " spaced ", "한글"]
NOT_WRITTEN = QuerySpec(answerable=False, reason="-", unsupported="집계한 값을 다시 집계")


def column(name, kind="varchar", **known):
    return ColumnKnowledge(name=name, type=kind, **known)


def knowledge(*, rule=False, **changed):
    """`rule`: rows of `is_test` Y are left out of every count."""
    orders = TableKnowledge(
        id=ORDERS,
        source_id="s",
        database="shop",
        name="orders",
        label="Orders",
        role="event",
        key_columns=["id"],
        key_verified=True,
        columns=[
            column("id", "bigint", role="identifier", label="Order"),
            column("day", "date", role="time", label="Day"),
            column("shop_id", role="identifier", label="Shop"),
            column(
                "state",
                role="code",
                label="State",
                value_labels={
                    "P": ValueLabel(meaning='Paid, "in full"'),
                    "R": ValueLabel(meaning="=Returned"),
                },
            ),
            column("memo", role="attribute", label="Memo"),
            column("amount", "decimal(38,10)", role="measure", label="Amount"),
            column("serial", "bigint", role="measure", label="Serial"),
            column("is_test", role="other", label="Test", excludes_rows_when="Y" if rule else None),
        ],
    )
    shops = TableKnowledge(
        id=SHOPS,
        source_id="s",
        database="shop",
        name="shops",
        label="Shops",
        role="dimension",
        key_columns=["shop_id"],
        key_verified=True,
        names={"shop_id": "shop_name"},
        columns=[
            column("shop_id", role="identifier", label="Shop"),
            column("shop_name", role="attribute", label="Shop name"),
        ],
    )
    made = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[orders, shops],
        joins=[
            JoinKnowledge(
                id="orders-shops",
                child_table=ORDERS,
                parent_table=SHOPS,
                pairs=[("shop_id", "shop_id")],
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
            )
        ],
        metrics=[],
        concepts=[],
        code_domains=[],
    )
    return made.model_copy(update=changed)


def fill(db, rows=ROWS):
    """The orders and the shops: `order_row` says each order."""
    db.execute("CREATE SCHEMA shop")
    db.execute(
        "CREATE TABLE shop.orders(id BIGINT, day DATE, shop_id VARCHAR, state VARCHAR,"
        " memo VARCHAR, amount DECIMAL(38,10), serial BIGINT, is_test VARCHAR)"
    )
    # Written by the engine itself: one row at a time takes it seconds.
    db.execute(
        "INSERT INTO shop.orders SELECT i, DATE '2020-01-01' + i,"
        " CASE WHEN i % 97 = 0 THEN NULL ELSE CAST(i % 50 AS VARCHAR) END,"
        " ['P', 'R', 'X', NULL][1 + i % 4], (?::VARCHAR[])[1 + i % ?],"
        " CAST((CASE WHEN i % 2 = 0 THEN '' ELSE '-' END)"
        " || CAST(12345678901234567890 + i AS VARCHAR) || '.0123456789' AS DECIMAL(38,10)),"
        " 9007199254740993 + i, 'N' FROM (SELECT CAST(range AS INTEGER) AS i FROM range(?))",
        [MEMOS, len(MEMOS), rows],
    )
    # A key past the last names no shop.
    db.execute("CREATE TABLE shop.shops(shop_id VARCHAR, shop_name VARCHAR)")
    db.execute(
        "INSERT INTO shop.shops SELECT CAST(range AS VARCHAR), 'Shop, ' || range FROM range(49)"
    )


def order_row(i):
    """What the orders hold of order `i`, as text: its shop, state, memo, amount and serial."""
    return {
        "Order": str(i),
        "Shop": None if i % 97 == 0 else str(i % 50),
        "State": ["P", "R", "X", None][i % 4],
        "Memo": MEMOS[i % len(MEMOS)],
        "Amount": f"{'-' if i % 2 else ''}{12345678901234567890 + i}.0123456789",
        "Serial": str(2**53 + 1 + i),
    }


def by(name, label="", **more):
    return Dimension(table=ORDERS, column=name, label=label or name, **more)


def figure(name, aggregation, label, **more):
    return Measure(table=ORDERS, column=name, aggregation=aggregation, label=label, **more)


def each_order(**more):
    """Every order, with a code, words, and figures of more digits than a double holds."""
    return QuerySpec(
        **{
            "answerable": True,
            "dimensions": [by("id", "Order"), by("state", "State"), by("memo", "Memo")],
            "measures": [figure("amount", "sum", "Amount"), figure("serial", "max", "Serial")],
            **more,
        }
    )


EACH_ORDER_SQL = (
    'SELECT t.id AS "Order", t.shop_id AS "Shop", t.state AS "State", t.memo AS "Memo", '
    'SUM(t.amount) AS "Amount", MAX(t.serial) AS "Serial" FROM shop.orders t GROUP BY 1, 2, 3, 4 '
    "ORDER BY 1"
)


def sparql(known):
    """Each order's amount, asked in SPARQL: the query, and what Ontop answers of it."""

    def of(name):
        return f"<{column_property(known, ORDERS, name)}>"

    asked = (
        "SELECT ?order (SUM(?amount) AS ?total) WHERE { "
        f"?r a <{table_class(known, ORDERS)}>; {of('id')} ?order; {of('amount')} ?amount "
        "} GROUP BY ?order"
    )
    [orders] = [t for t in known.tables if t.id == ORDERS]
    native = (
        'SELECT r."id" AS k, SUM(r."amount") AS s '
        f'FROM "{relation_schema(known)}"."{relation_name(orders)}" r GROUP BY r."id"'
    )
    head = (
        "ans1(order, total)\n"
        "CONSTRUCT [order, total] [order/RDF(k,xsd:integer), total/RDF(s,xsd:decimal)]\n"
        "NATIVE [k, s]"
    )
    return asked, {"sql": native, "head": head}


class Writer:
    """The model of the paths after the QuerySpec, which writes the SPARQL it was given."""

    def __init__(self, asked):
        self.asked = asked

    def converse(self, **_):
        given = {"answerable": True, "sparql": self.asked, "time_axis": None}
        return {
            "output": {"message": {"content": [{"toolUse": {"input": given}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


class World:
    def __init__(self, db, known=None):
        self.db, self.known = db, known or knowledge()
        # What the asker reads now, and what happens as a query of theirs starts.
        self.scope = EVERYTHING
        self.before = lambda sql, stop: None
        self.asked = []
        self.artifacts = InMemoryArtifactStore()
        self.knowledge = InMemoryKnowledgeRepository()
        self.version = self._published(None)
        self.questions = InMemoryQuestionRepository()
        self.files = InMemoryFullResultFiles()
        self.runner = QuestionRunner(
            questions=self.questions,
            knowledge=self.knowledge,
            artifacts=self.artifacts,
            sources=_sources(),
            model_id="m",
            model_client=lambda: Writer(sparql(self.known)[0]),
            query_factory=self._warehouse,
            scopes=lambda _project, _user: self.scope,
            review=False,
            operational=False,
            ontop_skip_after_error=False,
        )

    @property
    def making(self):
        return FullResults(self.runner, self.files)

    def publish(self, known):
        """`known` becomes the knowledge questions are read with."""
        self.known = known.model_copy(update={"version": self.version.version + 1})
        self.version = self._published(self.version)

    def _published(self, before):
        return publish_version(
            self.artifacts,
            self.knowledge,
            self.known,
            origin="test",
            applied="owner",
            replaces=before.version if before is not None else None,
        )

    def _warehouse(self, source, consume, max_scanned_bytes=None, *, stop=None, **_):
        def query(sql):
            self.asked.append(sql)
            self.before(sql, stop)
            found = self.db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in found.description],
                [[None if v is None else str(v) for v in row] for row in found.fetchall()],
                100,
                types=tuple(str(c[1]).lower() for c in found.description),
            )

        return query

    def answered(self, spec, question="Each order", **options):
        """The answer of one who reads the data as `scope` has them do."""
        known = self.runner.snapshot("p", "asker", self.scope)
        made = answer(
            question,
            known,
            engine=ReplayEngine(spec),
            client=self.runner.model_client(),
            model_id="m",
            run_sql=self.runner.sql_runner("p", known, self.scope),
            today=DAY,
            check=False,
            **options,
        )
        assert made.status == "answered", made.message
        return made

    def direct(self, monkeypatch, sql=EACH_ORDER_SQL, **written):
        """The answer of SQL the model writes."""
        monkeypatch.setattr(
            "core.query.direct.write_sql",
            lambda *_a, **_k: (WrittenSql(answerable=True, sql=sql, **written), {}),
        )
        made = self.answered(NOT_WRITTEN, later=self.runner.later("p", self.scope, today=DAY))
        assert made.engine == "direct", made.engine
        return made

    def ontop(self):
        """The answer of SPARQL the model writes."""
        self.runner.translate = lambda *_: sparql(self.known)[1]
        self.runner.direct = False
        made = self.answered(NOT_WRITTEN, later=self.runner.later("p", self.scope, today=DAY))
        assert made.engine == "ontop", made.engine
        return made

    def kept(self, made, **fields):
        """The question with its answer, as its run keeps it; again: in place of the one kept."""
        before = self.questions.get("p", "q")
        question = Question(
            **{
                "id": "q",
                "project_id": "p",
                "conversation_id": "c",
                "question": made.question,
                "asked_by": "asker",
                "asked_at": NOW,
                "reference_day": DAY,
                "status": "answered",
                "answer": made,
                "answered_within": AnsweredScope.of(self.scope),
                **fields,
            }
        )
        # As the table would give it back: a document, not the object.
        kept = read_stored(stored_json(question))
        kept._rev = before.rev if before is not None else 0
        self.questions.put(kept)
        return self.questions.get("p", "q")

    def ask(self, titles=(), **fields):
        """The whole result asked for, as the route does: whether a run is to start."""
        question, new = full_result.ask(
            self.questions, self.questions.get("p", "q"), self.scope, titles, **fields
        )
        return question, new

    def run(self, question=None):
        """The run asked for, made: how the question's file came out."""
        self.asked.clear()
        self.making.run(full_result_event(question or self.questions.get("p", "q")))
        return self.questions.get("p", "q").full_result

    def made(self, titles=()):
        """Asked for and made; the file's text."""
        question, new = self.ask(titles)
        assert new
        result = self.run(question)
        assert result.status == "ready", result.error
        return self.text(result)

    def text(self, result):
        [(key, body)] = self.files.items.items()
        assert key == f"projects/p/questions/q/full/{result.id}/rows.csv"
        assert result.size_bytes == len(body)
        return body.decode()


def _sources():
    kept = InMemorySourceRepository()
    kept.put(
        Source(
            id="s",
            project_id="p",
            kind="athena_glue",
            name="Synthetic warehouse",
            config={
                "role_arn": "arn:aws:iam::123456789012:role/Synthetic",
                "region": "ap-northeast-2",
                "databases": ["shop"],
                "output_location": "s3://synthetic/athena/",
            },
            created_at=NOW,
            updated_at=NOW,
        )
    )
    return kept


def screens_own(made, titles=None):
    """The CSV the screen makes of the rows it holds (AnswerData.tsx downloadAnswerCsv)."""
    numbers = [holds_numbers(kind) for kind in made.column_types]
    if not numbers:
        numbers = [False] * len(made.columns)
    head = line(titles or made.columns, [False] * len(made.columns))
    return BOM + "\n".join([head, *(line(row, numbers) for row in made.rows)])


def rows_of(text):
    """The file's rows as a spreadsheet reads them, its first line apart."""
    assert text.startswith(BOM)
    head, *rows = csv.reader(io.StringIO(text.removeprefix(BOM), newline=""))
    return head, rows
