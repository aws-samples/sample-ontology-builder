"""A member who may not read a document is told nothing it says, by any route.

What a document says is put wherever knowledge is: the words it defines, the figures
counted as it says, the kinds of thing and the relations it introduces, the definitions
read beside them, its name and its text. All of it here says MARK. vera may read every
table the documents are about, and neither document; ivan may read the same tables and was
granted both, one by itself and one with its collection. Every GET route, every reading
tool, every resource, every prompt a question of theirs is answered with, and all the
knowledge chat looks up for them. Synthetic throughout."""

import asyncio
import json
import re
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp.shared.uri_template import UriTemplate
from strands.models import Model

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
sys.path.append(str(Path(__file__).parents[3] / "core" / "tests"))
from test_document_definitions import ACTIVE, AMOUNT, analysis, document, knowledge_snapshot
from worded_knowledge import TABLES as WORDED
from worded_knowledge import worded_by, worded_knowledge

from application.documents.collection_store import Collection, CollectionImport
from application.documents.collections import prefix
from application.documents.document_store import outline_key, save_analysis, save_segment
from application.knowledge import evidence
from application.knowledge.chat_store import InMemoryChatRepository
from application.knowledge.document_definitions import (
    Comparer,
    adopted_term,
    with_calculations,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.knowledge_store import load_snapshot, publish_version
from application.projects.access import Role
from application.projects.source_store import Source
from core.analysis.athena import QueryResult
from core.documents.model import (
    ClassProposal,
    DocumentEntity,
    DocumentFinding,
    DocumentOverview,
    DocumentSource,
    ExampleApart,
    Outline,
    OutlineItem,
    Segment,
)
from core.knowledge import wording
from core.knowledge.definition_structure import RelatedRows, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import (
    Individual,
    Meaning,
    MeaningDecision,
    RelationType,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.knowledge.steward import Check
from core.query.document_held import document_id
from core.query.firewall import DataScope
from core.sources.athena_glue import AthenaGlueConfig
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client
from knoria_steward.conversation import Services, turn

MARK = "zqx"
NOW = datetime(2026, 12, 24, tzinfo=UTC)
TABLES = frozenset({"shop.vendor", "shop.purchase", "shop.seller"})
GUIDE, BUNDLED, COLLECTION, IMPORT = "doc-guide", "doc-bundled", "manuals", "import-1"
CITED = f"document:{GUIDE}#analysis-1/segment-0"
COUNTED = "A vendor with at least one approved order, zqx rule"
OWN = "Vendors our own people like"
ASKED = "How much did the active vendors sell to us?"
# A word a manual alone defines: what it says of it is given to who asks.
BANDED = "Which approval band is each vendor in?"
BAND = "zqx: the amount a role may approve"
# What only one of the two says, and what only both of them do.
OF_THE_GUIDE = (
    "zqx tier", "zqx adopted", "zqx vendor", "zqx supplies", "zqx_supplies", "zqx rule",
    "zqx lapse rate", "zqx: orders over 5,000", "zqx purchasing policy", "zqx: as the policy",
    "zqx: on trial", "zqx: of the day", "zqx size", "zqx spread",
)  # fmt: skip
OF_THE_MANUAL = (
    "zqx manual", "zqx/manual", "zqx: of a manual", "zqx held", "zqx: of a collection",
    "zqx: found in all of them", "zqx: a word to define", BAND, "zqx struck", "zqx: it strikes",
    "zqx: suspended", "zqx: of the hour",
)  # fmt: skip
OF_BOTH = ("zqx several", "zqx: of several documents")
LANGUAGES = ("en", "ja")
# How the definition adopted from the policy is computed: with a code and a reason the manual
# alone gives, and nothing that names the manual, as one was stored before that was kept.
COMPUTED = {
    "held": {
        "id": document_id(GUIDE, "Zqx adopted"),
        "term": "Zqx adopted",
        "kind": "measures",
        "table": "shop.vendor",
        "whole": True,
        "words": "zqx: adopted",
        "measures": [
            {
                "aggregation": "count_distinct",
                "table": "shop.vendor",
                "column": "vendor_id",
                "label": "Zqx adopted",
                "filters": [
                    {
                        "table": "shop.vendor",
                        "column": "active_flag",
                        "op": "!=",
                        "value": "Zqx struck",
                    }
                ],
            }
        ],
    },
    "grounds": ["zqx: it strikes these"],
    "rows_told": [{"says": "zqx: these are in no figure"}],
    "still_asks": [{"name": "zqx", "why": "which_rows", "asks": "zqx: those on hold too?"}],
    "written_with": {"Approval band": "0" * 16},
}

# Two figures the policy defines, each with rules of its own and of the manual told beside it
# (ReadCalculation.in_it, not_in_it): one waits for its owner and was read to nothing held, and
# one is adopted, with a calculation the manual has a part in.
SIZE, SIZED = "Order size", "zqx size: the average amount of an order"
SPREAD, SPANNED = "Order spread", "zqx spread: the largest amount of an order"
RULED = ("What is the order size?", "What is the order spread?")
ON_TRIAL, SUSPENDED = "zqx: on trial, an order is left out", "zqx: suspended, it is left out"
RULES = {
    "in_it": [{"says": ON_TRIAL}, {"says": SUSPENDED, "of": [BUNDLED]}],
    "not_in_it": [
        {"says": "zqx: of the day of approval", "of_day": True},
        {"says": "zqx: of the hour of approval", "of": [BUNDLED], "of_day": True},
    ],
}


def _amounts(aggregation: str) -> dict:
    """How a figure of the orders is read: as a structure, and as the measure of a calculation."""
    return {"table": "shop.purchase", "aggregation": aggregation, "column": "subtotal"}


ADOPTED = DocumentDefinition(
    word=SPREAD,
    meaning=SPANNED,
    kind="metric",
    document_id=GUIDE,
    document_name="Zqx purchasing policy.pdf",
    structure={"mapped": True, **_amounts("max")},
    calculation={
        "held": {
            "id": document_id(GUIDE, SPREAD),
            "term": SPREAD,
            "kind": "measures",
            "table": "shop.purchase",
            "whole": True,
            "words": SPANNED,
            "measures": [{**_amounts("max"), "label": SPREAD}],
        },
        "taken_from": [BUNDLED],
        **RULES,
    },
)

STRUCTURES = {
    COUNTED: StructuredDefinition(
        mapped=True,
        table="shop.vendor",
        aggregation="count_distinct",
        column="vendor_id",
        related_rows=[RelatedRows(table="shop.purchase")],
    ),
    SIZED: StructuredDefinition(mapped=True, **_amounts("avg")),
}
COMPARER = Comparer(structure=lambda _snapshot, _tables, _word, meaning: STRUCTURES.get(meaning))


def _forms(text: str) -> dict[str, TextForm]:
    return {
        lang: TextForm(label=f"{text} {lang}", description=text, origin="edited", basis="b")
        for lang in LANGUAGES
    }


def _said(known):
    """The knowledge with each kind of item a document's words are put in, and beside
    them a word a person defined."""

    def term(word: str, meaning: str, source: str, **more) -> TermKnowledge:
        return TermKnowledge(
            term=word, meaning=meaning, source=source, added_by="alice", added_at=NOW, **more
        )

    flagged = [TermRef(table="shop.vendor", column="active_flag", values=["Y"])]
    spend = Meaning(
        id="meaning_0123456789abcdef",
        labels={"en": "Zqx spend"},
        alt_labels={"en": ["zqx outlay"]},
        definition="zqx: all we paid",
        scope_note="zqx: of the year",
        decision=MeaningDecision(decided_by="alice", decided_at=NOW, evidence=[CITED]),
    )
    vendor, seller = known.concepts
    known.tables[1].columns[0].type = "double"
    return known.model_copy(
        update={
            "terms": [
                term(
                    "Zqx tier", "zqx: a first tier vendor", CITED, refers=flagged, i18n=_forms(MARK)
                ),
                term("House vendor", "zqx: as the policy says", "alice", refers=flagged),
                term("Zqx manual word", "zqx: of a manual", f"document:{BUNDLED}", refers=flagged),
                term("Zqx held", "zqx: of a collection", f"collection:{COLLECTION}:{IMPORT}"),
                term("Zqx several", "zqx: of several documents", "document-links"),
                term(
                    "Zqx adopted",
                    "zqx: adopted",
                    "alice",
                    document_definition={
                        "word": "Zqx adopted",
                        "meaning": "zqx: adopted",
                        "document_id": GUIDE,
                        "quotes": ["zqx: adopted"],
                        "calculation": COMPUTED,
                    },
                ),
                term("Liked vendor", OWN, "alice", refers=flagged),
                adopted_term(known, ADOPTED, term(SPREAD, SPANNED, f"document:{GUIDE}")),
            ],
            "concepts": [
                # Of a table of theirs, and in the document's words.
                vendor.model_copy(
                    update={
                        "source": CITED,
                        "label": "Zqx vendor",
                        "description": "zqx: who sells to us",
                        "synonyms": ["zqx supplier"],
                        "i18n": _forms(MARK),
                        "broader": ["zqx_party"],
                    }
                ),
                seller,
                seller.model_copy(
                    update={
                        "name": "zqx_party",
                        "label": "Zqx party",
                        "description": "zqx: a party to a contract",
                        "identifiers": [],
                        "source": CITED,
                    }
                ),
            ],
            "relation_types": [
                RelationType(
                    name="zqx_supplies",
                    label="Zqx supplies",
                    description="zqx: supplies to",
                    domain="vendor",
                    range="seller",
                    source=CITED,
                )
            ],
            "individuals": [
                Individual(name="Zqx Harbour", description="zqx: a site", source=CITED)
            ],
            "metrics": [
                # Counted now as the document says (the evidence says so, not the metric).
                ACTIVE.model_copy(update={"description": "zqx: as the policy counts"}),
                AMOUNT.model_copy(update={"meaning_id": spend.id}),
            ],
            "meanings": [spend],
        }
    )


def _worded(known):
    """And with each text a document's words can be in, in them once, alone in its item."""
    known = _said(known)
    more, _ = worded_knowledge()
    kinds = ("tables", "concepts", "concept_relations", "relation_types", "individuals")
    return known.model_copy(
        update={
            name: [*getattr(known, name), *getattr(more, name)]
            for name in (*kinds, "metrics", "terms", "meanings")
        }
    )


class World:
    def __init__(self, app, client, as_user, model, *, said=None, stated=None):
        self.app, self.client, self.as_user, self.model = app, client, as_user, model
        self.said, self.stated = said or _said, stated or (lambda statement: statement)
        self.project = client.post(
            "/projects", json={"name": "Vendors"}, headers=as_user("alice")
        ).json()["id"]
        self.root = f"/projects/{self.project}"
        for who in ("vera", "ivan"):
            app.state.projects.add_member(self.project, who, Role.VIEWER)
            app.state.projects.set_scope(self.project, who, DataScope(tables=TABLES | WORDED))
        self._publish()
        self._documents()
        app.state.project_graph.refresh(self.project)
        self.grant("document", GUIDE, ["ivan"])
        self.grant("collection", COLLECTION, ["ivan"])

    def _publish(self) -> None:
        state = self.app.state
        state.sources.put(
            Source(
                id="s",
                project_id=self.project,
                kind="athena_glue",
                name="Shop",
                config=AthenaGlueConfig(
                    role_arn="arn:aws:iam::123456789012:role/CustomerDataAccess",
                    region="ap-northeast-2",
                    databases=["shop"],
                    output_location="s3://results/athena/",
                ),
                created_at=NOW,
                updated_at=NOW,
            )
        )
        known = self.said(knowledge_snapshot()).model_copy(update={"project_id": self.project})
        version = publish_version(
            state.artifacts,
            state.knowledge,
            known,
            origin="test",
            applied="automatic",
            replaces=None,
        )
        stored = load_snapshot(state.artifacts, version)
        meant = evidence.meanings(stored)
        ledger = evidence.carry(None, stored)
        for target in ("term:house vendor", f"metric:{ACTIVE.id}"):
            ledger.definitions[target] = evidence.Support(
                meaning=meant[target], ownership="document", references=[CITED]
            )
        # Whose each text is, as those items say themselves: nothing was approved here.
        ledger.words = evidence.words_of(ledger, stored) | (
            worded_by(stored, f"document:{GUIDE}") if self.said is _worded else {}
        )
        state.artifacts.put_json(
            evidence.key(self.project, version.version), ledger.model_dump_json()
        )

    def _documents(self) -> None:
        state = self.app.state
        records = state.document_collection_records
        head = records.put(
            Collection(
                id=COLLECTION,
                project_id=self.project,
                name="Zqx manuals",
                created_by="alice",
                created_at=NOW,
            ),
            None,
        )
        records.put_import(
            CollectionImport(
                id=IMPORT,
                collection_id=COLLECTION,
                project_id=self.project,
                created_at=NOW,
                created_by="alice",
                phase="review",
                total=1,
                completed=1,
            ),
            None,
        )
        records.put(
            head.model_copy(update={"document_ids": [BUNDLED], "active_import": IMPORT}),
            head.version,
        )
        kept = prefix(self.project, COLLECTION, IMPORT)
        unit = {
            "path": "zqx/manual.md",
            "title": "Zqx manual",
            "document_id": BUNDLED,
            "change": "new",
        }
        for part, found in (
            ("summary", {"about": MARK, "findings": [{"text": "zqx: found in all of them"}]}),
            ("proposals", [{"title": "zqx: a word to define"}]),
            (
                "manifest",
                {"units": [unit], **{k: [] for k in ("missing", "skipped", "tables", "warnings")}},
            ),
        ):
            state.document_files.put_json(f"{kept}/{part}.json", json.dumps(found))
        intake = ExpansionIntake(
            state.expansion_registry, "observe", state.identifiers, state.knowledge
        )
        rules = [rule for told in RULES.values() for rule in told]
        of_policy = [rule for rule in rules if "of" not in rule]
        of_manual = [rule for rule in rules if "of" in rule]
        guide = analysis(
            GUIDE,
            ("definition", "Active vendor", COUNTED),
            ("metric", "Zqx lapse rate", "zqx: vendors without an order over all vendors"),
            ("rule", "", "zqx: orders over 5,000 need a director"),
            ("metric", SIZE, SIZED),
            *(("rule", "", rule["says"]) for rule in of_policy),
        )
        manual = analysis(
            BUNDLED,
            ("definition", "Approval band", BAND),
            *(("rule", "", rule["says"]) for rule in of_manual),
        )
        bundled = DocumentSource(
            collection_id=COLLECTION, import_id=IMPORT, path="zqx/manual.md", title="Zqx manual"
        )
        for held, read in (
            (document(GUIDE, "Zqx purchasing policy.pdf"), guide),
            (document(BUNDLED, "Zqx manual.md").model_copy(update={"source": bundled}), manual),
        ):
            held = held.model_copy(
                update={"project_id": self.project, "segments": 1, "content_version": 1}
            )
            quoted = [s.evidence for s in read.statements][:1]
            read = read.model_copy(
                update={
                    "project_id": self.project,
                    "content_version": 1,
                    "statements": [self.stated(s) for s in read.statements],
                    "summary": "zqx: what it is about",
                    "overview": DocumentOverview(
                        purpose="zqx: who approves what",
                        topics=[MARK],
                        findings=[DocumentFinding(text="zqx: found", evidence=quoted)],
                    ),
                    "entities": [
                        DocumentEntity(
                            id="e1", name="Zqx Harbour", concept="vendor", mentions=quoted
                        )
                    ],
                    "class_proposals": [
                        ClassProposal(
                            name="zqx_grade",
                            label="Zqx grade",
                            description="zqx: a grade",
                            evidence=quoted,
                        )
                    ],
                }
            )
            state.documents.put(held)
            save_analysis(state.document_files, read)
            text = " ".join(s.text for s in read.statements)
            save_segment(
                state.document_files,
                self.project,
                held.id,
                Segment(index=0, kind="section", text=text),
                1,
            )
            state.document_files.put_json(
                outline_key(self.project, held.id, 1),
                Outline(
                    document_id=held.id,
                    items=[OutlineItem(index=0, kind="section", title="Zqx heading")],
                ).model_dump_json(),
            )
            intake.document(held, read, comparer=COMPARER)
        known = load_snapshot(state.artifacts, state.knowledge.active(self.project))
        policy = state.documents.get(self.project, GUIDE)
        assert with_calculations(state.expansion_records, policy, known, self._ruled) == 1

    @staticmethod
    def _ruled(_catalog, definitions, _related):
        """The definitions of the policy, with what was read of the one that waits."""
        read = {"calculation": ReadCalculation(why="open", **RULES)}
        return [d.model_copy(update=read) if d.word == SIZE else d for d in definitions]

    def grant(self, kind: str, target: str, readers: list[str]) -> None:
        held = self.app.state.document_access.records.get(
            self.project, f"DOCUMENT_ACCESS#{kind}:{target}"
        )
        response = self.client.put(
            f"{self.root}/knowledge/project-graph/document-access",
            json={
                "target_kind": kind,
                "target_id": target,
                "readers": readers,
                "reason": "test",
                **({"revision": held.revision} if held else {}),
            },
            headers=self.as_user("alice"),
        )
        assert response.status_code == 200, response.text

    def ask(self, who: str, text: str = ASKED, **more) -> tuple[dict, str]:
        """The question as its asker is served it, and all a model was sent for it."""
        before = len(self.model.calls)
        response = self.client.post(
            f"{self.root}/questions", json={"question": text, **more}, headers=self.as_user(who)
        )
        assert response.status_code == 202, response.text
        sent = self.model.calls[before:]
        assert sent, "no model was asked"
        return response.json(), json.dumps(sent, ensure_ascii=False, default=str)

    def read(self, who: str, id: str) -> dict:
        response = self.client.get(f"{self.root}/questions/{id}", headers=self.as_user(who))
        assert response.status_code == 200, response.text
        return response.json()


SPENT = {"answerable": True, "measures": [{"metric": AMOUNT.id, "label": "Purchase amount"}]}


@pytest.fixture
def world(app, client, as_user, model):
    built = World(app, client, as_user, model)
    model.spec = SPENT
    return built


def says(text: str) -> bool:
    return MARK in text.casefold()


def _choices(schema: dict) -> list[str]:
    """Every value a parameter is one of, where it is one of some."""
    some = [schema, *schema.get("anyOf", [])]
    return [str(value) for each in some for value in each.get("enum", [])]


def _some(given: str | list[str] | None) -> list[str]:
    return given if isinstance(given, list) else [given] if given else []


def every_get(world, who: str) -> dict[str, str]:
    """What each GET route of the project says to `who`, by its path, asked as the page
    that shows it asks: with every path and query of it that names what is here."""
    asked, _ = world.ask(who)
    values = {
        "project_id": world.project,
        "document_id": GUIDE,
        "import_id": IMPORT,
        "collection_id": COLLECTION,
        "question_id": asked["id"],
        "conversation_id": asked["conversation_id"],
        "number": "1",
        "index": "0",
    }
    active = world.app.state.knowledge.active(world.project)
    known = load_snapshot(world.app.state.artifacts, active)
    given = {
        "document": GUIDE,
        "document_id": GUIDE,
        "collection_id": COLLECTION,
        "version": "1",
        "query": "vendor",
        "words": "vendor",
        "search": "vendor",
        "path": "manual.md",
        "page": "0",
        "standalone": "false",
        "include_connections": "true",
        "include_deferred": "true",
        "include_resolved": "true",
        "include_observations": "true",
        "needs_review": "false",
        "target": [f"metric:{m.id}" for m in known.metrics],
        "metric": [m.id for m in known.metrics],
        "table": [t.id for t in known.tables],
        "language": "ko",
        "days": "30",
        "grouped": "true",
    }
    said: dict[str, str] = {}
    for path, operations in world.app.openapi()["paths"].items():
        operation = operations.get("get")
        if operation is None or path.startswith("/prompts"):
            continue
        url = re.sub(r"{(\w+)}", lambda m: values.get(m[1], "none"), path)
        named = [p for p in operation.get("parameters", []) if p["in"] == "query"]
        offered = {p["name"]: _choices(p["schema"]) or _some(given.get(p["name"])) for p in named}
        required = {
            p["name"]: next(iter(offered[p["name"]]), "none") for p in named if p.get("required")
        }
        tries = [required]
        tries += [{**required, name: v} for name, some in offered.items() for v in some]
        shown = []
        for query in tries:
            response = world.client.get(url, params=query, headers=world.as_user(who))
            assert response.status_code < 500, (path, query, response.text[:300])
            shown.append(response.text)
        said[path] = "\n".join(shown)
    return said


def every_tool(world, who: str) -> dict[str, str]:
    """What each reading tool an agent is given says to `who`."""
    calls = {
        "list_metrics": [{}, {"query": "vendor"}],
        "get_metric": [{"metric_id": ACTIVE.id}, {"metric_id": AMOUNT.id}],
        "describe_knowledge": [{}, {"table": "shop.vendor"}],
        "explore_project_knowledge": [{}, {"query": "vendor"}],
        "get_related_knowledge": [
            {"document_id": GUIDE},
            {"table": "shop.vendor"},
            {"metric": AMOUNT.id},
            {"metric": ACTIVE.id},
        ],
        "list_knowledge_versions": [{}],
        "get_source_context": [{}],
        "list_document_collections": [{}],
        "get_document_collection": [{"import_id": IMPORT}],
        "list_documents": [{}, {"query": "policy"}],
        "search_documents": [{"query": "vendor", "mode": "words"}],
        "get_document_knowledge": [{"document_id": GUIDE}, {"document_id": BUNDLED}],
        "get_document_evidence": [{"document_id": GUIDE, "segment_index": 0}],
    }

    async def told() -> dict[str, str]:
        found = {}
        async with project_client(world.app, Principal(who, who), world.project) as tools:
            for name, arguments in calls.items():
                heard = []
                for given in arguments:
                    try:
                        heard.append(json.dumps(await tools.call(name, **given), default=str))
                    except Exception as error:
                        heard.append(str(error))
                found[name] = "\n".join(heard)
        return found

    return asyncio.run(told())


def every_resource(world, who: str) -> dict[str, str]:
    """What each resource of the MCP server says to `who`, by its template: of either
    document, at the revision its owner reads it at."""
    asked, _ = world.ask(who)

    async def told() -> dict[str, str]:
        async with project_client(world.app, Principal("alice", "alice"), world.project) as tools:
            listed = await tools.call("list_documents")
        found: dict[str, list[str]] = {}
        async with project_client(world.app, Principal(who, who), world.project) as tools:
            served = await tools._client.list_resource_templates()
            for template in served.resource_templates:
                for document in listed["documents"]:
                    versioned = "analysis_version" in template.uri_template
                    revision = "publication_revision" if versioned else "source_revision"
                    uri = UriTemplate.parse(template.uri_template).expand(
                        {
                            "project_id": world.project,
                            "question_id": asked["id"],
                            "conversation_id": asked["conversation_id"],
                            "document_id": document["id"],
                            "analysis_version": str(document["analysis_version"]),
                            "source_revision": document[revision],
                            "segment_index": "0",
                        }
                    )
                    try:
                        heard = json.dumps(await tools.page(uri), ensure_ascii=False)
                    except Exception as error:
                        heard = str(error)
                    found.setdefault(template.uri_template, []).append(heard)
        return {template: "\n".join(heard) for template, heard in found.items()}

    return asyncio.run(told())


class LooksUp(Model):
    """A model of the knowledge chat that looks one thing up and is done, with all each call
    of it was sent."""

    def __init__(self, kind: str, id: str):
        self.asks = json.dumps({"kind": kind, "id": id})
        self.sent: list[str] = []

    def update_config(self, **config):
        pass

    def get_config(self):
        return {}

    async def structured_output(self, *args, **kwargs):
        raise NotImplementedError
        yield

    async def stream(self, messages, *given, **more):
        self.sent.append(json.dumps([messages, given, more], ensure_ascii=False, default=str))
        first = len(self.sent) == 1
        asked = {"toolUse": {"toolUseId": "t1", "name": "look_up"}}
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"start": asked if first else {}}}
        said = {"toolUse": {"input": self.asks}} if first else {"text": "ok"}
        yield {"contentBlockDelta": {"delta": said}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use" if first else "end_turn"}}


def every_look_up(world, who: str) -> dict[str, str]:
    """What the model of the knowledge chat is sent for `who`, by what it looks up: everything
    the knowledge names, and either document. Less the name it asks by, which it is given back
    though no such thing is there. Its services are the chat's own (knoria_steward.main): its
    runner reads none of the documents' definitions."""
    state = world.app.state
    known = load_snapshot(state.artifacts, state.knowledge.active(world.project))
    named = {
        "term": [t.term for t in known.terms],
        "concept": [c.name for c in known.concepts],
        "metric": [m.id for m in known.metrics],
        "table": [t.id for t in known.tables],
        "document": [GUIDE, BUNDLED],
    }
    runner = replace(state.question_runner, definitions=None, definitions_revision=None)
    services = Services(
        projects=state.projects,
        chats=InMemoryChatRepository(),
        changes=state.knowledge_changes,
        documents=state.documents,
        questions=runner.questions,
        artifacts=state.artifacts,
        files=state.document_files,
        snapshot=runner.snapshot,
        read_by=runner.read_by,
        relations=state.question_runner.relations,
        measurer=lambda _project, _user: lambda _asked: Check(label="n"),
        model_id="m",
        region="ap-northeast-2",
    )
    asked = {"project_id": world.project, "message": "What is it?"}

    async def told(kind: str, id: str) -> str:
        model = LooksUp(kind, id)
        async for _ in turn(replace(services, model=model), who, asked):
            pass
        assert len(model.sent) == 2, model.sent
        return model.sent[-1].replace(id, "it")

    return {
        f"look_up {kind} {id}": asyncio.run(told(kind, id))
        for kind, ids in named.items()
        for id in ids
    }


def test_no_route_says_what_a_document_says_to_a_member_not_granted_it(world):
    told = {who: every_get(world, who) for who in ("alice", "vera", "ivan")}
    leaked = [path for path, text in told["vera"].items() if says(text)]
    assert not leaked, {p: _around(told["vera"][p]) for p in leaked}
    named = [path for path, text in told["vera"].items() if (GUIDE in text or BUNDLED in text)]
    assert not named, {p: _around(told["vera"][p], GUIDE) for p in named}
    # The same routes say it to those who may read it: nothing here is a page left empty.
    owner = {path for path, text in told["alice"].items() if says(text)}
    granted = {path for path, text in told["ivan"].items() if says(text)}
    knowledge = "/projects/{project_id}/knowledge"
    documents = "/projects/{project_id}/documents"
    assert (
        {
            f"{knowledge}/pages",
            f"{knowledge}/project-graph",
            f"{documents}",
            f"{documents}/{{document_id}}",
            f"{documents}/{{document_id}}/segments",
        }
        <= granted
        <= owner
    )
    assert len(owner) > 15, sorted(owner)
    # And a word a person defined is everyone's.
    assert OWN in told["vera"][f"{knowledge}/pages"]


def test_each_text_a_document_can_have_put_in_the_knowledge_is_its_readers_alone(
    app, client, as_user, model
):
    """Every route, tool and prompt, where each of those texts is in an item of its own that
    is a person's besides (worded_knowledge)."""
    world = World(app, client, as_user, model, said=_worded)
    model.spec = SPENT
    told = every_get(world, "vera") | every_tool(world, "vera")
    for text in (ASKED, BANDED, *RULED, "How many sales by status?"):
        asked, sent = world.ask("vera", text)
        told[text] = json.dumps([asked, world.read("vera", asked["id"])]) + sent
    leaked = {place: _around(text) for place, text in told.items() if says(text)}
    assert not leaked, leaked
    # The page of the knowledge has each of them for who may read the document.
    active = load_snapshot(app.state.artifacts, app.state.knowledge.active(world.project))
    words = worded_by(active, f"document:{GUIDE}")
    page = client.get(f"{world.root}/knowledge/pages", headers=as_user("alice")).text
    given = {
        text
        for target, kind, item in wording.items(active)
        for texts in wording.said(kind, item).values()
        for mark, text in texts.items()
        if mark in words.get(target, {}) and not text.startswith("[")
    }
    assert len(given) > 60
    assert {text for text in given if text not in page} == set()


def test_a_page_kept_for_its_reader_is_another_once_a_document_is_given_or_taken_back(world):
    """What a person is served is kept by what they may read (the knowledge's pages, the
    graph's): their tables are the same throughout, their documents are not."""

    def told() -> set[str]:
        return {path for path, text in every_get(world, "ivan").items() if says(text)}

    def give(*readers: str) -> None:
        world.grant("document", GUIDE, list(readers))
        world.grant("collection", COLLECTION, list(readers))

    before = told()
    assert any("project-graph" in path for path in before)
    assert any("knowledge/pages" in path for path in before)
    give()
    assert told() == set()
    give("ivan")
    assert told() == before


def test_no_tool_of_an_agent_says_what_a_document_says_to_a_member_not_granted_it(world):
    told = {who: every_tool(world, who) for who in ("alice", "vera", "ivan")}
    leaked = [name for name, text in told["vera"].items() if says(text)]
    assert not leaked, {n: _around(told["vera"][n]) for n in leaked}
    read = {name for name, text in told["ivan"].items() if says(text)}
    assert {
        "explore_project_knowledge",
        "list_documents",
        "get_document_knowledge",
        "get_document_evidence",
        "get_metric",
        "get_related_knowledge",
    } <= read


def test_the_knowledge_chat_is_told_what_a_document_says_for_who_may_read_it_alone(world):
    told = {who: every_look_up(world, who) for who in ("alice", "vera", "ivan")}
    leaked = [name for name, text in told["vera"].items() if says(text)]
    assert not leaked, {n: _around(told["vera"][n]) for n in leaked}
    named = [name for name, text in told["vera"].items() if (GUIDE in text or BUNDLED in text)]
    assert not named, {n: _around(told["vera"][n], GUIDE) for n in named}
    adopted = "look_up term Zqx adopted"
    for who in ("alice", "ivan"):
        assert "zqx: adopted" in told[who][adopted], who


def test_no_resource_says_what_a_document_says_to_a_member_not_granted_it(world):
    told = {who: every_resource(world, who) for who in ("alice", "vera", "ivan")}
    leaked = [name for name, text in told["vera"].items() if says(text)]
    assert not leaked, {n: _around(told["vera"][n]) for n in leaked}
    # Those of the documents and the knowledge say it to who may read it. An analysis made
    # beside the data keeps its own words to who reads all of the data (get_analysis).
    read = {name for name, text in told["ivan"].items() if says(text)}
    owner = {name for name, text in told["alice"].items() if says(text)}
    held = {name for name in told["alice"] if "/documents/" in name or "/knowledge" in name}
    assert len(held) == 6 and held <= owner
    assert {name.split("{?")[0].rpartition("/")[2] for name in held - read} == {"analysis"}


@pytest.mark.parametrize(
    ("kind", "target", "own", "others", "other"),
    [
        ("document", GUIDE, OF_THE_GUIDE, OF_THE_MANUAL, BUNDLED),
        ("collection", COLLECTION, OF_THE_MANUAL, OF_THE_GUIDE, GUIDE),
    ],
    ids=["the policy", "the manuals"],
)
def test_a_member_granted_one_of_the_documents_is_told_what_that_one_says(
    world, kind, target, own, others, other
):
    app, who = world.app, "nora"
    app.state.projects.add_member(world.project, who, Role.VIEWER)
    app.state.projects.set_scope(world.project, who, DataScope(tables=TABLES))
    world.grant(kind, target, ["ivan", who])

    def told(reader: str) -> dict[str, str]:
        found = every_get(world, reader) | every_tool(world, reader)
        found |= every_resource(world, reader) | every_look_up(world, reader)
        for text in (ASKED, BANDED, *RULED):
            asked, sent = world.ask(reader, text)
            found[text] = json.dumps([asked, world.read(reader, asked["id"])]) + sent
        return {place: text.casefold() for place, text in found.items()}

    heard = told(who)
    for words in (*others, *OF_BOTH, other):
        said = [place for place, text in heard.items() if words in text]
        assert not said, (words, {p: _around(heard[p], words) for p in said})
    # Of the one they were granted they are told all that who was granted both is told.
    both, one = "\n".join(told("ivan").values()), "\n".join(heard.values())
    given = {words for words in (*own, *others) if words in both}
    assert len(given & set(own)) > 5 and len(given & set(others)) > 5
    assert [words for words in own if words in given and words not in one] == []


@pytest.mark.parametrize(
    "written",
    [
        SPENT,
        {"answerable": False, "reason": "No way to count it."},
    ],
    ids=["answered", "given to each path in turn"],
)
def test_no_model_is_sent_what_a_document_says_for_a_member_not_granted_it(world, written):
    world.model.spec = written
    for text in (ASKED, BANDED, *RULED):
        asked, sent = world.ask("vera", text)
        assert not says(sent), _around(sent)
        assert GUIDE not in sent and BUNDLED not in sent
        served = json.dumps([asked, world.read("vera", asked["id"])])
        assert not says(served), _around(served)
        # What their own people say is sent all the same.
        assert OWN in sent
    # And what the documents say to who may read them: a word undecided yet, and the name
    # of the manual that says it, to a member of all of the data alone (held_in_view).
    _, sent = world.ask("alice", BANDED)
    assert BAND in sent and "Zqx manual.md" in sent and "Zqx tier" in sent
    _, sent = world.ask("ivan", BANDED)
    assert "Zqx tier" in sent and "Zqx manual word" in sent
    # So with the rules told beside a figure of theirs, to who reads part of the data.
    for text in RULED:
        _, sent = world.ask("ivan", text)
        assert ON_TRIAL in sent and SUSPENDED in sent, text


# What the case that the policy works its order size out in comes to by its rule, and as it is
# written there.
CASE = ExampleApart(by_rule="8462.25", written="7391.75")


def _worked_apart(statement):
    """The statement of the order size, of a policy that says two things of it."""
    return (
        statement.model_copy(update={"example_apart": CASE})
        if statement.term == SIZE
        else statement
    )


def test_two_figures_of_a_word_are_told_to_the_readers_of_their_document_alone(
    app, client, as_user, model, source_queries
):
    """An answer by the word tells both to who may read the document. Who may not is given the
    same rows, and neither number by any route, nor that there are two."""
    world = World(app, client, as_user, model, stated=_worked_apart)
    written = 'SELECT avg("subtotal") AS "Order size" FROM "shop"."purchase"'
    source_queries.result = QueryResult([SIZE], [["12.5"]], 0)
    heard: dict[str, dict[str, str]] = {}
    for who in ("alice", "ivan", "vera"):
        model.spec = {"answerable": True, "sql": written}
        asked, sent = world.ask(who, RULED[0])
        served = world.read(who, asked["id"])
        assert served["answer"]["rows"] == [["12.5"]], served
        told = [
            note["params"]
            for note in served["answer"]["notes"]
            if note["code"] == "figure.document_example_apart"
        ]
        assert told == ([{"word": SIZE, **CASE.model_dump()}] if who != "vera" else []), who
        model.spec = SPENT
        heard[who] = every_get(world, who) | every_tool(world, who) | every_resource(world, who)
        heard[who] |= every_look_up(world, who) | {
            "sent to a model": sent,
            "served": json.dumps([asked, served]),
        }

    def places(who: str) -> set[str]:
        numbers = (CASE.by_rule, CASE.written)
        return {p for p, text in heard[who].items() if any(n in text for n in numbers)}

    assert not places("vera"), {p: heard["vera"][p][:300] for p in places("vera")}
    # An analysis made beside the data is for who reads all of the data (get_analysis).
    assert places("ivan") == {"served"} < places("alice")


def test_a_document_taken_back_is_gone_from_the_answers_made_with_it(world):
    asked, sent = world.ask("ivan")
    assert "Zqx tier" in sent
    assert world.read("ivan", asked["id"])["answer"]["sql"]
    pages = f"{world.root}/knowledge/pages"
    assert says(world.client.get(pages, headers=world.as_user("ivan")).text)
    world.grant("document", GUIDE, [])
    # The answer may be written as the document says, and nothing tells: withheld whole,
    # where it is read alone and where its conversation is read.
    kept = world.read("ivan", asked["id"])
    assert kept["withheld"] == "source.access" and not kept.get("answer")
    turns = world.client.get(
        f"{world.root}/conversations/{asked['conversation_id']}/questions",
        headers=world.as_user("ivan"),
    ).json()["questions"]
    assert [t["withheld"] for t in turns] == ["source.access"]
    # What is kept of the knowledge to answer faster is not what they read before.
    shown = world.client.get(pages, headers=world.as_user("ivan")).text
    assert "Zqx tier" not in shown and "Zqx vendor" not in shown
    # The collection is still theirs, and says what it says.
    assert "Zqx manual word" in shown
    # A follow-up is not told the turn before it.
    again, sent = world.ask("ivan", "And by month?", conversation_id=asked["conversation_id"])
    assert "Zqx tier" not in sent and asked["answer"]["sql"] not in sent
    assert world.read("ivan", again["id"])["withheld"] == ""
    # Granted again, it is read again.
    world.grant("document", GUIDE, ["ivan"])
    assert world.read("ivan", asked["id"])["answer"]["sql"]


def test_nothing_done_with_an_answer_taken_back_or_asked_of_the_document_says_it(world):
    asked, _ = world.ask("ivan")
    sql = asked["answer"]["sql"]
    world.grant("document", GUIDE, [])
    world.app.state.answer_translation_enabled = True
    for path, body, answered in (
        (f"questions/{asked['id']}/compare", {}, 403),
        (f"questions/{asked['id']}/feedback", {"helpful": False}, 200),
        (f"questions/{asked['id']}/remember", {"assumption": 0}, 403),
        (f"chat/questions/{asked['id']}/wording", {"language": "en"}, 403),
        (
            f"knowledge/project-graph/documents/{GUIDE}/meanings",
            {"other": BUNDLED, "term": "Active vendor"},
            404,
        ),
    ):
        response = world.client.post(
            f"{world.root}/{path}", json=body, headers=world.as_user("ivan")
        )
        assert response.status_code == answered, (path, response.text[:300])
        assert sql not in response.text and not says(response.text), path


def test_a_collection_taken_back_takes_its_documents_words_with_it(world):
    asked, sent = world.ask("ivan")
    assert "Zqx manual word" in sent
    world.grant("collection", COLLECTION, [])
    assert world.read("ivan", asked["id"])["withheld"] == "source.access"
    shown = world.client.get(f"{world.root}/knowledge/pages", headers=world.as_user("ivan")).text
    assert "Zqx manual word" not in shown and "Zqx held" not in shown
    assert "Zqx tier" in shown
    _, sent = world.ask("ivan", BANDED)
    assert BAND not in sent and "Zqx manual" not in sent


def test_a_member_of_all_of_the_data_kept_to_part_of_it_loses_what_the_documents_said(world):
    app = world.app
    app.state.projects.add_member(world.project, "dora", Role.VIEWER)
    asked, sent = world.ask("dora")
    assert "Zqx tier" in sent and world.read("dora", asked["id"])["answer"]["sql"]
    app.state.projects.set_scope(world.project, "dora", DataScope(tables=TABLES))
    assert world.read("dora", asked["id"])["withheld"] == "source.access"
    # Asked again within what they read, it is answered.
    again, sent = world.ask("dora")
    assert not says(sent) and world.read("dora", again["id"])["answer"]["sql"]


def _around(text: str, word: str = MARK) -> str:
    at = text.casefold().find(word)
    return text[max(0, at - 160) : at + 160]


def test_a_reply_that_shows_no_rows_says_whether_its_readers_data_or_a_document_was_taken(world):
    """What it says may be in the document's words, and is withheld whole; the reader is told
    their data changed where it did, and of a document nothing."""
    world.model.spec = {"answerable": False, "reason": "No way to count it."}
    asked, _ = world.ask("ivan")
    before = world.read("ivan", asked["id"])
    assert before["withheld"] == "" and not before["answer"]["sql"]
    world.grant("document", GUIDE, [])
    kept = world.read("ivan", asked["id"])
    assert kept["withheld"] == "source.access" and not kept.get("answer")
    world.grant("document", GUIDE, ["ivan"])
    assert world.read("ivan", asked["id"])["answer"]
    fewer = frozenset(sorted(TABLES)[:1])
    world.app.state.projects.set_scope(world.project, "ivan", DataScope(tables=fewer))
    assert world.read("ivan", asked["id"])["withheld"] == "access.narrowed"
