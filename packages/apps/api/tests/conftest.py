import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from application.settings import Settings
from core.analysis.athena import QueryResult
from core.analysis.interpret import InterpretationResult, Metric, TableInterpretation
from core.analysis.profile import TableProfile
from core.sources.athena_glue import SourceUnreachable
from core.sources.catalog import Catalog, Column, Table
from core.tests.header_fake import answer as header_answer
from knoria_api.app import create_app
from knoria_api.auth import Principal, Unauthenticated


class HeaderAuthenticator:
    """Tests act as different users by sending "Bearer <sub>"."""

    def authenticate(self, authorization: str) -> Principal:
        scheme, _, sub = authorization.partition(" ")
        if scheme != "Bearer" or not sub:
            raise Unauthenticated("missing")
        return Principal(sub=sub, username=sub)


class FakeConnector:
    def __init__(self):
        self.tables = ["sales_txn", "user_mst"]
        self.fail = False
        self.sessions: list[str] = []

    def list_databases(self, access, session_name):
        self.sessions.append(session_name)
        if self.fail:
            raise SourceUnreachable("고객 역할에 접속하지 못했습니다. AccessDenied")
        return ["game_dw", "game_meta"]

    def capture(self, config, session_name):
        self.sessions.append(session_name)
        if self.fail:
            raise SourceUnreachable("테이블 목록을 읽지 못했습니다. AccessDenied")
        return Catalog(
            captured_at=datetime.now(UTC),
            databases=config.databases,
            tables=[
                Table(
                    database=config.databases[0],
                    name=n,
                    location=f"s3://customer-lake/{config.databases[0]}/{n}/",
                    columns=[Column(name="guid", type="string")],
                )
                for n in self.tables
            ],
        )


@pytest.fixture
def connector() -> FakeConnector:
    return FakeConnector()


class FakeProfiler:
    """Profiles every table as scanning `scanned` bytes; tables named in `fail` fail."""

    def __init__(self):
        self.scanned = 1_000
        self.fail: set[str] = set()
        # Tables refused for a cause outside their data (a grant missing), and tables
        # read in part for the data's own (a malformed file).
        self.refuse: set[str] = set()
        self.partial: set[str] = set()
        self.calls: list[str] = []

    def __call__(self, source, table, meter):
        self.calls.append(table.name)
        if table.name in self.fail:
            return TableProfile(
                database=table.database, table=table.name, status="failed", error="HIVE_BAD_DATA"
            )
        if table.name in self.refuse:
            return TableProfile(
                database=table.database,
                table=table.name,
                status="failed",
                error="not authorized to perform: glue:GetPartition",
                cause="access.denied",
            )
        if table.name in self.partial:
            meter.consume(self.scanned)
            return TableProfile(
                database=table.database,
                table=table.name,
                status="partial",
                sample_rows=10,
                scanned_bytes=self.scanned,
                unreadable_columns=["end_dt"],
                error="HIVE_BAD_DATA: Malformed ORC file",
            )
        meter.consume(self.scanned)
        return TableProfile(
            database=table.database,
            table=table.name,
            status="profiled",
            sample_rows=10,
            scanned_bytes=self.scanned,
        )


@pytest.fixture
def profiler() -> FakeProfiler:
    return FakeProfiler()


def _selected(ctas):
    """A CSV CTAS's columns and the types it casts them to (csv_files.ctas_sql): a column
    selected as it is is text."""
    found = [
        (m.start(), m[2], m[1])
        for m in re.finditer(r'AS ([a-z]+(?:\(\d+,\d+\))?)\) AS "(\w+)"', ctas)
    ] + [(m.start(), m[1], "string") for m in re.finditer(r'(?:SELECT |, )"(\w+)" AS "\1"', ctas)]
    return [Column(name=name, type=kind) for _, name, kind in sorted(found)]


class FakeWarehouse:
    """Our account's lake, in memory: uploads are bytes, CTAS creates catalog tables."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.tables: dict[tuple[str, str], Table] = {}
        self.sql: list[str] = []
        self.lossy: dict[str, int] = {}
        # Of the lost values, those written with a leading zero (leading_zero_rows_sql).
        self.zeros: dict[str, int] = {}
        self.dropped: list[str] = []

    def location(self, key):
        return f"s3://lake/{key}"

    def upload_url(self, key, expires_s):
        return f"https://upload.test/{key}"

    def size_of(self, key):
        return len(self.objects[key]) if key in self.objects else None

    def head_bytes(self, key, count):
        return self.objects[key][:count]

    def transcode(self, source_key, target_key, encoding):
        self.objects[target_key] = self.objects[source_key].decode(encoding).encode()

    def ensure_database(self, database, project_id):
        pass

    def query(self, sql, project_id):
        self.sql.append(sql)
        if sql.startswith("SELECT count_if"):
            names = [
                part.rsplit(" AS ", 1)[1].strip('"')
                for part in sql[7:].split(" FROM ")[0].split(", count_if")
            ]
            counts = self.zeros if sql.startswith("SELECT count_if(regexp_replace") else self.lossy
            return QueryResult(names, [[str(counts.get(n, 0)) for n in names]], 0)
        if sql.startswith("SELECT max(length(regexp_extract("):
            # Each decimal column's digits (decimal_shape_sql): as many as one value writes.
            names = re.findall(r" AS ([wfe][0-9]+)", sql)
            return QueryResult(names, [["0" if n[0] == "e" else "3" for n in names]], 0)
        if sql.startswith("CREATE TABLE"):
            database, table = [p.strip('"') for p in sql.split()[2].split(".")]
            location = re.search(r"external_location = '([^']+)'", sql)
            self.tables[(database, table)] = Table(
                database=database,
                name=table,
                location=location[1] if location else "",
                columns=_selected(sql) or [Column(name="c", type="string")],
            )
        return QueryResult([], [], 0)

    def replace_table(self, database, table, staging):
        before = self.tables[(database, table)]
        made = self.tables[(database, staging)]
        self.tables[(database, table)] = made.model_copy(update={"name": table})
        return before.location

    def drop_table(self, database, table):
        self.dropped.append(table)
        self.tables.pop((database, table), None)

    def delete_prefix(self, prefix):
        # AwsCsvWarehouse's refusal: every version goes, so a folder below the top alone.
        if not prefix.endswith("/") or prefix.strip("/").count("/") < 1:
            raise ValueError(f"not a folder below the lake's top level: {prefix!r}")
        self.objects = {k: v for k, v in self.objects.items() if not k.startswith(prefix)}

    def capture(self, database):
        return Catalog(
            captured_at=datetime.now(UTC),
            databases=[database],
            tables=sorted(
                (t for (d, _), t in self.tables.items() if d == database), key=lambda t: t.name
            ),
        )


class FakeSourceQueries:
    """Athena where the source lives: every query succeeds and returns no rows (`result`),
    its scan billed to the run."""

    def __init__(self):
        self.sql: list[str] = []
        self.limits: list[int | None] = []
        self.result = QueryResult([], [], 0)

    def __call__(self, source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            self.sql.append(sql)
            self.limits.append(max_scanned_bytes)
            consume(self.result.scanned_bytes)  # billed to the run, as source_query does
            return self.result

        return query


def fake_interpret(table, profile, relationships, neighbours, *, language="ko", held=()):
    """Proposes one row-count metric per table, without a model."""
    return InterpretationResult(
        database=table.database,
        table=table.name,
        status="interpreted",
        interpretation=TableInterpretation(
            description=f"{table.name} 테이블",
            role="event",
            grain="1건",
            grain_columns=[],
            concepts=[],
            columns=[],
            metrics=[
                Metric(
                    name=f"{table.name}_rows",
                    label="건수",
                    description="행 수",
                    aggregation="count",
                )
            ],
        ),
    )


class FakeModel:
    """Bedrock converse that always answers with `spec` through the tool."""

    def __init__(self):
        self.spec: dict = {"answerable": False, "reason": "모름"}
        self.questions: list[str] = []
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        last = request["messages"][-1]["content"][0]
        # A spec sent back is told as the tool call's result (intent._sent_back).
        result = last.get("toolResult", {}).get("content", [last])
        self.questions.append("".join(c["text"] for c in result))
        return {
            "output": {"message": {"content": [{"toolUse": {"input": self.spec}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def source_queries() -> FakeSourceQueries:
    return FakeSourceQueries()


@pytest.fixture
def warehouse() -> FakeWarehouse:
    return FakeWarehouse()


@pytest.fixture
def settings() -> Settings:
    # A release flag the operator's local.env sets (mise loads it) is not the tests' default.
    return Settings(auth_mode="dev", stop_questions=False)


def fake_translate(items, base):
    """Writes no form: a test's versions are those its edits make (test_knowledge_languages
    writes them)."""
    from core.knowledge.translate import Batch

    return Batch()


@pytest.fixture
def app(settings, connector, profiler, warehouse, source_queries, model):
    built = create_app(
        settings=settings,
        authenticator=HeaderAuthenticator(),
        athena_glue=connector,
        profile_fn=profiler,
        query_factory=source_queries,
        interpret_fn=fake_interpret,
        csv_warehouse=warehouse,
        model_client=lambda: model,
        translate_fn=fake_translate,
    )
    # The fake model answers every call with one spec; the review is tested in core.
    built.state.question_runner.review = False
    # Document overview behavior is exercised with grounded model answers in its own tests.
    if hasattr(built.state.document_starter, "_pipeline"):
        built.state.document_starter._pipeline.summary_invoke = None
        built.state.document_starter._pipeline.render_office = None
        built.state.document_starter._pipeline.index_document = None
        # A workbook's header rows as the header-role model reads them (header_fake).
        built.state.document_starter._pipeline.header_invoke = header_answer
        built.state.document_starter._pipeline.read_text = faked_reading(
            built.state.document_starter._pipeline
        )
    return built


@pytest.fixture
def reading_fake():
    """What fakes a pipeline's text-segment reading from its page_fn and invoke."""
    return faked_reading


def faked_reading(pipeline):
    """A text segment's one call, as the tests' fakes answer it: the page as the
    pipeline's `page_fn` reads it, the extraction as its `invoke` answers it (read when
    called, so a test replacing either is read)."""
    from core.documents.extract import Extraction, payload
    from core.documents.reading import SegmentReading

    def read(segment, context, whole):
        if pipeline.page_fn is None or pipeline.invoke is None:
            raise RuntimeError("a test reading a document fakes its page_fn and invoke")
        page = pipeline.page_fn(segment, None)
        response = pipeline.invoke(payload([segment], context))
        [answer] = [b["toolUse"]["input"] for b in response["output"]["message"]["content"]]
        return SegmentReading(page=page, pieces=[([segment], Extraction.model_validate(answer))])

    return read


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def as_user():
    def headers(sub: str) -> dict[str, str]:
        return {"authorization": f"Bearer {sub}"}

    return headers


class ReviewedClient:
    """Legacy behavior tests act as a client that has read its edit's current contents.

    Guard-contract tests use the ordinary client, so missing or stale readings are
    still tested as raw requests. This fixture adds no authorization or data writes.
    """

    def __init__(self, client):
        self.client = client

    def __getattr__(self, name):
        return getattr(self.client, name)

    def post(self, url, **kwargs):
        import re

        from pydantic import TypeAdapter, ValidationError

        from application.knowledge.impact_reading import impact_token
        from core.knowledge.edit import Change

        match = re.match(r"/projects/([^/]+)/knowledge/(changes|chats)(.*)", url)
        if not match:
            return self.client.post(url, **kwargs)
        project, kind, tail = match.groups()
        body = dict(kwargs.get("json") or {})
        if not (tail.endswith("/apply") or (kind == "changes" and not tail and body.get("apply"))):
            return self.client.post(url, **kwargs)
        state = self.client.app.state
        version = state.knowledge.active(project)
        base = version.version if version else 1
        applies = []
        raw = body.get("changes", [])
        if kind == "changes" and tail == "/apply":
            applies = body.get("ids", [])
        elif kind == "changes" and tail.endswith("/apply"):
            applies = [tail.split("/")[1]]
        elif kind == "chats":
            parts = tail.split("/")
            chat = state.knowledge_chats.get(project, parts[1])
            proposal = chat.messages[int(parts[3])].proposal if chat else None
            if proposal:
                applies, raw = proposal.applies, proposal.changes
        waiting = [state.knowledge_changes.get(project, id) for id in set(applies)]
        waiting = sorted((c for c in waiting if c), key=lambda c: (c.created_at, c.id))
        try:
            changes = [c for s in waiting for c in s.changes] + TypeAdapter(
                list[Change]
            ).validate_python(raw)
        except ValidationError:
            return self.client.post(
                url,
                **{
                    **kwargs,
                    "json": {**body, "base_version": base, "impact_token": "invalid-input"},
                },
            )
        body.setdefault("base_version", base)
        body.setdefault(
            "impact_token",
            impact_token(
                project,
                base,
                changes,
                applies,
                source_revision=state.knowledge.source_revision(project),
            ),
        )
        return self.client.post(url, **{**kwargs, "json": body})


@pytest.fixture
def reviewed_client(app):
    with TestClient(app) as client:
        yield ReviewedClient(client)


class Scoped:
    """A project's first analysis writes scoped identifiers (registered_source): its tables
    and members carry registry ids, not the physical names a test writes. `scoped(project,
    value)`: `value` (a string, or lists, tuples and dicts of them, keys too) with each
    physical table name ('db.table', or the prefix of 'db.table.column') and each metric's
    name as legacy knowledge wrote its id ('db.table.metric') replaced by the active
    knowledge's id; `scoped.physical(project, value)` the other way."""

    def __init__(self, app):
        self.app = app

    def _names(self, project: str) -> tuple[dict[str, str], dict[str, str]]:
        from application.knowledge.knowledge_store import load_snapshot

        version = self.app.state.knowledge.active(project)
        assert version is not None, "the project has no active knowledge yet"
        snapshot = load_snapshot(self.app.state.artifacts, version)
        tables = {f"{t.database}.{t.name}": t.id for t in snapshot.tables}
        named = {t.id: f"{t.database}.{t.name}" for t in snapshot.tables}
        members = {f"{named[m.table]}.{m.name}": m.id for m in snapshot.metrics if m.table in named}
        return tables, members

    @staticmethod
    def _walk(value, tables: dict[str, str], members: dict[str, str]):
        if isinstance(value, str):
            if value in members:
                return members[value]
            if value in tables:
                return tables[value]
            for name, id in tables.items():
                if value.startswith(name + "."):
                    return id + value[len(name) :]
            return value
        if isinstance(value, list | tuple):
            return type(value)(Scoped._walk(v, tables, members) for v in value)
        if isinstance(value, dict):
            return {
                Scoped._walk(k, tables, members): Scoped._walk(v, tables, members)
                for k, v in value.items()
            }
        return value

    def __call__(self, project: str, value):
        tables, members = self._names(project)
        return self._walk(value, tables, members)

    def physical(self, project: str, value):
        tables, members = self._names(project)
        return self._walk(
            value,
            {id: name for name, id in tables.items()},
            {id: name for name, id in members.items()},
        )


@pytest.fixture
def scoped(app) -> Scoped:
    return Scoped(app)


@pytest.fixture(autouse=True)
def _probes_measured_anew():
    """A value probe's answers kept across questions (value_probe, by project, version and
    value) never carry from one test's knowledge to another's."""
    from core.query.value_probe import forget_measured

    forget_measured()
    yield
    forget_measured()
