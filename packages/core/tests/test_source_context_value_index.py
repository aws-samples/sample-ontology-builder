from collections import Counter
from datetime import UTC, datetime

import pytest

from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    ValueLabel,
)
from core.source_context import project
from core.source_context.model import BoundContext, Revision, TermChoice
from core.source_context.terms import OTHER_DEFINITION

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def table(name, values, *, source="source", labels=(), role="code"):
    return TableKnowledge(
        id=f"db.{name}",
        source_id=source,
        database="db",
        name=name,
        columns=[
            ColumnKnowledge(
                name="state",
                type="string",
                role=role,
                values=values,
                value_labels={value: ValueLabel(meaning=value) for value in labels},
            )
        ],
    )


def refs(tables, term="uploaded", synonyms=()):
    return [
        (ref.table, ref.column, ref.values)
        for ref in project.value_refs(
            tables, TermChoice(term=term, meaning="meaning", synonyms=list(synonyms)), "source"
        )
    ]


def test_value_matches_keep_source_column_and_raw_value_order():
    tables = [
        table(
            "first",
            ["UP-LOADED", "SHIPPED", "UP-LOADED", " uploaded "],
            labels=["uploaded", "READY"],
        ),
        table("foreign", ["UPLOADED"], source="other"),
        table("second", ["READY", "uploaded"], role="dimension"),
        table("measure", ["UPLOADED"], role="measure"),
    ]
    assert refs(tables, synonyms=["READY", "up_loaded"]) == [
        ("db.first", "state", ["UP-LOADED", " uploaded ", "uploaded", "READY"]),
        ("db.second", "state", ["READY", "uploaded"]),
    ]


def test_value_ambiguity_limit_counts_matching_columns_within_the_source():
    tables = [table(str(index), ["UPLOADED"]) for index in range(4)]
    assert refs(tables) == []
    assert len(refs(tables[:3])) == 3
    assert len(refs([*tables[:3], table("foreign", ["UPLOADED"], source="other")])) == 3


@pytest.mark.parametrize("word", ["AB", "123", "\uff11\uff12\uff13", "a-b"])
def test_short_or_numeric_values_do_not_establish_term_references(word):
    assert refs([table("values", [word])], word) == []


def test_casefolded_unicode_words_use_the_same_normalized_matching_rules():
    assert refs([table("values", ["SSSS", "고객회사"])], "ßß", ["고객_회사"]) == [
        ("db.values", "state", ["SSSS", "고객회사"])
    ]


@pytest.mark.parametrize("requirement", ["resource", "definition_required", "lifetime"])
def test_non_definition_choices_do_not_infer_value_references(requirement):
    choice = TermChoice(term="uploaded", meaning="meaning", requirement=requirement)
    assert project.value_refs([table("values", ["UPLOADED"])], choice, "source") == []
    choice = choice.model_copy(update={"requirement": "definition", "meaning": OTHER_DEFINITION})
    assert project.value_refs([table("values", ["UPLOADED"])], choice, "source") == []


def runtime_fixture(choices, values):
    revision = Revision(
        id="r" * 64,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=BoundContext(
            source_id="source",
            catalog_key="capture",
            materials=[],
            datasets=[],
            collections=[],
            bindings=[],
            terms=choices,
        ),
    )
    snapshot = KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[table("values", values)],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=[
            TermKnowledge(
                term=choice.term,
                meaning=choice.meaning,
                refers=[],
                source=project.context_source(revision),
                added_by="editor",
                added_at=NOW,
            )
            for choice in choices
        ],
    )
    return snapshot, revision


def test_runtime_normalizes_catalog_values_once_per_call_without_a_global_cache(monkeypatch):
    probe = "catalog value that no term names"
    choices = [TermChoice(term=f"concept {index}", meaning="meaning") for index in range(100)]
    snapshot, revision = runtime_fixture(choices, [probe])
    calls = Counter()
    original = project.normalized

    def counted(text):
        calls[text] += 1
        return original(text)

    monkeypatch.setattr(project, "normalized", counted)
    assert len(project.runtime_view(snapshot, [revision], whole=True)["terms"]) == 100
    assert calls[probe] == 1
    project.runtime_view(snapshot, [revision], whole=True)
    assert calls[probe] == 2


def test_a_new_projection_rechecks_changed_values_instead_of_reusing_prior_refs():
    choice = TermChoice(term="uploaded", meaning="meaning")
    first, revision = runtime_fixture([choice], ["UPLOADED"])
    before = project.apply_context(first, revision)
    assert before.terms[0].refers[0].values == ["UPLOADED"]
    changed = before.model_copy(update={"tables": [table("values", ["SHIPPED"])]})
    after = project.apply_context(changed, revision)
    assert after.terms[0].refers == []
    assert before.terms[0].refers[0].values == ["UPLOADED"]
