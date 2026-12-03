"""Source-context terms linked to what they name: a group or service to its datasets,
a term's other names to theirs, a term that is a column's value to that column."""

import sys
from pathlib import Path

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.firewall import DataScope, visible
from core.query.linking import documents
from core.query.prompt_knowledge import needed_tables
from core.source_context.bind import normalized
from core.source_context.model import (
    BoundContext,
    Citation,
    Claim,
    Collection,
    Dataset,
    Material,
    MaterialRef,
    Revision,
    TermChoice,
)
from core.source_context.project import apply_context, runtime_view
from core.source_context.terms import aliases, scope_targets, suggest_terms

sys.path.insert(0, str(Path(__file__).parent))
from test_source_grounding import NOW

REF = MaterialRef(document_id="doc", purpose="schema", analysis_version=1)
ORDERS = Collection(id="orders", name="orders", service="Shop", group="Retail")
CARTS = Collection(id="carts", name="carts", service="Shop", group="Retail")
INVOICES = Collection(id="invoices", name="invoices", service="Billing", group="Retail")
CITE = Citation(segment=0, quote="q", start=0, end=1)


def claim(id, collection="", kind="field", term="", description="", path=()):
    return Claim(
        id=id,
        collection=collection,
        kind=kind,
        term=term,
        description=description,
        path=list(path),
        citation=CITE,
    )


def material(*claims):
    return Material(ref=REF, collections=[ORDERS, CARTS, INVOICES], claims=list(claims))


def by_term(terms):
    return {t.term: t for t in terms}


def test_each_group_and_service_is_a_term_referring_to_its_collections():
    found = by_term(suggest_terms([material(claim("a", "orders", path=["k:id"]))]))
    assert found["Shop"].collections == ["orders", "carts"]
    assert found["Billing"].collections == ["invoices"]
    assert found["Retail"].collections == ["orders", "carts", "invoices"]
    assert "orders" not in found["Shop"].meaning  # no collection named in the meaning
    assert found["Shop"].citation == CITE


def test_a_documented_term_of_the_service_s_name_is_kept_and_no_second_one_is_added():
    documented = claim("t", kind="term", term="Shop", description="온라인 판매 서비스")
    found = [t for t in suggest_terms([material(documented)]) if t.term == "Shop"]
    assert len(found) == 1
    assert found[0].meaning == "온라인 판매 서비스"
    assert found[0].collections == ["orders", "carts"]


def test_other_names_by_token_point_where_their_names_do():
    assert aliases("Shop/Store") == ["Shop", "Store"]
    # The names a definition says are the same are its reading's (StatementShape.synonyms:
    # "Shop과 Store는 같은 서비스이다", "Store is also called Shop", "Shop 서비스").
    assert aliases("Store", ["Shop"]) == ["Shop"]
    assert aliases("Store", ["store"]) == []  # its own word
    collections = [ORDERS, CARTS, INVOICES]
    assert scope_targets(["shop"], collections) == ["orders", "carts"]
    assert scope_targets(["order"], collections) == []  # a collection's name: exact only
    # A word inside a term's name is not its name: "Shop 활성" is defined, not Shop.
    assert scope_targets(["Shop 활성"], collections) == []

    said = claim("t", kind="term", term="Store", description="Shop과 Store는 같은 서비스이다.")
    said = said.model_copy(update={"synonyms": ["Shop"]})
    [store] = [t for t in suggest_terms([material(said)]) if t.term == "Store"]
    assert store.collections == ["orders", "carts"]
    assert store.synonyms == ["Shop"]


def test_a_statements_other_names_are_its_claims_synonyms():
    from core.documents.model import DocumentStatement, Evidence, StatementShape
    from core.source_context.materials import with_statements

    statement = DocumentStatement(
        id="s1",
        kind="definition",
        term="Shop 서비스",
        text="Shop 서비스는 온라인 판매 서비스이다.",
        evidence=Evidence(segment=0, quote="Shop 서비스", start=0, end=8),
        shape=StatementShape(synonyms=["Shop"]),
    )
    [held] = with_statements(Material(ref=REF), [statement]).claims
    assert held.synonyms == ["Shop"]
    [term] = [t for t in suggest_terms([material(held)]) if t.term == "Shop 서비스"]
    assert term.collections == ["orders", "carts"]


def words_are_unique(terms):
    """Confirmation's rule: no word, term or synonym, twice (case and spacing aside)."""
    keys = [normalized(w) for t in terms for w in [t.term, *t.synonyms]]
    return all(keys) and len(keys) == len(set(keys))


def test_a_listed_group_or_service_is_a_term_for_each_part_once():
    first = Collection(id="a", name="a", service="kme, kc", group="Retail")
    second = Collection(id="b", name="b", service="KC; KME", group="Retail")
    found = by_term(suggest_terms([Material(ref=REF, collections=[first, second], claims=[])]))
    assert set(found) == {"kme", "kc", "Retail"}
    assert found["kme"].collections == ["a", "b"]
    assert found["kc"].collections == ["a", "b"]
    assert found["kme"].synonyms == []
    assert words_are_unique(found.values())


def test_suggestions_sharing_a_word_or_synonym_are_one_term():
    both = claim("t1", kind="term", term="Shop/Store", description="판매 서비스")
    one = claim("t2", kind="term", term="store", description="매장 서비스")
    one = one.model_copy(update={"synonyms": ["Shop"]})
    terms = suggest_terms([material(both, one)])
    assert words_are_unique(terms)
    [term] = [t for t in terms if normalized(t.term) in {"shopstore", "store", "shop"}]
    # The plainer of two equally cited definitions; the other's names join it.
    assert term.term == "store" and term.meaning == "매장 서비스"
    assert {normalized(s) for s in term.synonyms} == {"shop", "shopstore"}
    assert set(term.collections) == {"orders", "carts"}


def test_a_word_the_knowledge_defines_otherwise_is_not_suggested():
    documented = claim("t", kind="term", term="Billing", description="청구 서비스")
    defined = {"Shop": "사람이 정한 뜻", "청구": "사람이 정한 다른 뜻", "Retail": "같은 뜻"}
    documented = documented.model_copy(update={"synonyms": ["청구"]})
    found = by_term(suggest_terms([material(documented)], defined))
    # Shop (a service) and Billing (its synonym is defined) are left out; Retail's
    # generated meaning differs from the knowledge's, so it is left out too.
    assert set(found) == set()
    same = {"Billing": "청구 서비스"}
    found = by_term(suggest_terms([material(documented)], same))
    assert found["Billing"].meaning == "청구 서비스"
    assert set(found) == {"Billing", "Shop", "Retail"}


def snapshot():
    def table(id, *columns):
        return TableKnowledge(
            id=id,
            source_id="source",
            database="db",
            name=id.split(".")[1],
            columns=[ColumnKnowledge(name="id", type="string", role="identifier"), *columns],
        )

    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            table(
                "db.orders",
                ColumnKnowledge(
                    name="state", type="string", role="code", values=["UPLOADED", "SHIPPED"]
                ),
            ),
            table("db.carts"),
            table("db.invoices"),
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def revision(terms):
    return Revision(
        id="r" * 64,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=BoundContext(
            source_id="source",
            catalog_key="capture",
            materials=[],
            collections=[ORDERS, CARTS, INVOICES],
            datasets=[
                Dataset(
                    id=c.id,
                    source_id="source",
                    root_table=f"db.{c.id}",
                    tables=[f"db.{c.id}"],
                    collection_id=c.id,
                )
                for c in [ORDERS, CARTS, INVOICES]
            ],
            bindings=[],
            terms=terms,
        ),
    )


def projected(terms):
    rev = revision(terms)
    found = apply_context(snapshot(), rev)
    found._source_context = runtime_view(found, [rev], whole=True)
    return found, rev


SHOP = TermChoice(term="Shop", meaning="판매 서비스", collections=["orders", "carts"])
UPLOADED = TermChoice(term="uploaded", meaning="업로드를 마친 상태")


def test_a_linked_term_roots_its_tables_and_enters_the_link_index():
    found, _ = projected([SHOP])
    shop = by_term(found.terms)["Shop"]
    assert [(r.table, r.column) for r in shop.refers] == [("db.orders", None), ("db.carts", None)]
    assert needed_tables(found, [], "Shop 주문 수") >= {"db.orders", "db.carts"}
    index = documents(found)
    assert "shop" in index["db.carts"] and "shop" not in index["db.invoices"]
    assert [t["term"] for t in found._source_context["terms"]] == ["Shop"]


def test_a_term_that_is_a_column_s_value_refers_to_it_and_labels_it():
    found, rev = projected([UPLOADED])
    term = by_term(found.terms)["uploaded"]
    assert [(r.table, r.column, r.values) for r in term.refers] == [
        ("db.orders", "state", ["UPLOADED"])
    ]
    state = next(c for c in found.table("db.orders").columns if c.name == "state")
    assert state.value_labels["UPLOADED"].meaning == "업로드를 마친 상태"
    # The runtime view expects the refers it was written with: the term is shown.
    assert [t["term"] for t in runtime_view(found, [rev], whole=True)["terms"]] == ["uploaded"]
    # A term waiting for one definition names no value.
    waiting = UPLOADED.model_copy(update={"requirement": "definition_required"})
    found, _ = projected([waiting])
    assert by_term(found.terms)["uploaded"].refers == []


def test_a_scoped_reader_sees_a_linked_term_on_what_they_may_see_only():
    found, rev = projected([SHOP, UPLOADED])
    scope = DataScope(tables=frozenset({"db.carts", "db.invoices"}))
    seen = visible(found, scope)
    shop = by_term(seen.terms)["Shop"]
    assert [r.table for r in shop.refers] == ["db.carts"]
    # A term on a value of a table they may not see is not shown at all.
    assert "uploaded" not in by_term(seen.terms)
    view = runtime_view(seen, [rev], whole=False)
    assert "db.orders" not in str(view)


def test_a_merged_term_asks_for_criteria_only_where_the_meaning_it_keeps_does():
    """The tenant's customerId, defined plainly, shares the word with a deletion record's
    customerId that two materials word differently (two alternatives, criteria asked):
    merged, the term keeps the plain definition and asks nothing; the member's alternatives
    stay its own for review. A word whose kept meaning is still to choose asks as before."""
    from core.source_context.model import TermChoice
    from core.source_context.terms import OTHER_DEFINITION, merged

    plain = TermChoice(
        term="customerId (tenants)",
        meaning="고객사 기본 주키",
        synonyms=["customerId"],
    )
    worded_twice = TermChoice(
        term="deleteInformation.customerId",
        meaning=f"고객사 ID{OTHER_DEFINITION}고객사의 고유 ID",
        synonyms=["customerId"],
        requirement="definition_required",
    )
    [term] = merged([plain, worded_twice])
    assert term.term == "customerId (tenants)" and term.requirement == "definition"
    assert "deleteInformation.customerId" in term.synonyms
    [alone] = merged([worded_twice])
    assert alone.requirement == "definition_required"


def test_a_definition_of_a_collection_s_own_data_is_no_scope_of_its_tables():
    from core.knowledge.concept_roles import scope_terms, service_groups

    # "orders" names its collection by the collection's own name, "id (carts)" a field of
    # one: each defines that data. "Shop" names the collections by their service.
    orders = TermChoice(term="orders", meaning="주문 문서 하나가 한 행", collections=["orders"])
    field = TermChoice(
        term="id (carts)",
        meaning="장바구니의 id는 주키이며 orders와 carts를 잇는다",
        collections=["orders", "carts"],
        synonyms=["id", "carts"],
    )
    found, _ = projected([SHOP, orders, field])
    terms = by_term(found.terms)
    assert terms["orders"].describes_tables and terms["id (carts)"].describes_tables
    assert not terms["Shop"].describes_tables
    # Still the tables they are about, for linking...
    assert [r.table for r in terms["orders"].refers] == ["db.orders"]
    # ...but no scope: a question naming "id" is not narrowed to them, and services
    # holding one kind of record are not joined into one by it.
    assert [t.term for t in scope_terms(found)] == ["Shop"]
    assert {g.name for g in service_groups(found).values()} == {"Shop"}


def test_a_group_or_listed_service_name_groups_the_collections_it_names():
    from core.source_context.terms import groups_collections

    listed = Collection(id="x", name="users", service="kme, kc", group="Common")
    assert groups_collections(["kc"], [listed])
    assert groups_collections(["Common"], [listed])
    assert groups_collections(["KE", "KFM"], [Collection(id="y", name="devices", group="KE")])
    assert not groups_collections(["users", "customerId"], [listed])
