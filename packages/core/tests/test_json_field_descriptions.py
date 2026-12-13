import json

from core.analysis.field_dictionary import field_descriptions
from core.analysis.json_text import AS_JSON, JsonField
from core.knowledge.json_columns import with_field_columns
from core.query import intent
from core.query.firewall import DataScope, visible
from core.source_context.field_descriptions import with_field_descriptions
from core.source_context.project import apply_context
from core.tests.test_source_grounding import revision, snapshot

TABLE = "db.registry"
COLUMN = "assigned_at"


def field(*path):
    return JsonField(path=list(path), kind="text", seen=2)


def test_paths_follow_literal_keys_and_schema_properties_only():
    fields = [field("run", "reading"), field("run.reading"), field("Run", "reading")]
    fields += [field("run", 0), field("run", AS_JSON, "reading"), field("no_entry")]
    expected = {"run.reading": "Session observation", '["run.reading"]': "Literal dot"}
    tree = {"run": {"reading": "Session observation"}, "run.reading": "Literal dot"}
    schema = {
        "run": {"properties": {"reading": {"description": "Session observation"}}},
        "run.reading": {"description": "Literal dot"},
        "no_entry": "not a property schema",
    }
    assert field_descriptions(json.dumps({"fields_meaning": tree}), fields) == expected
    assert field_descriptions(json.dumps({"properties": schema}), fields) == expected
    assert not field_descriptions(
        '{"fields_meaning":{"run.reading":"x","run.reading":"y"}}', fields
    )
    assert not field_descriptions(json.dumps({"source": {"properties": schema}}), fields)
    assert not field_descriptions(
        json.dumps({"properties": schema, "fields_meaning": tree}), fields
    )


def dictionary(word):
    return json.dumps({"fields_meaning": {"level": word}})


def known():
    result = snapshot()
    parent = result.tables[0].columns[1]
    parent.type = "string"
    parent.json_fields = [field("level")]
    parent.source_description = dictionary("Physical catalog")
    parent.description = dictionary("A model guess")
    return result


def prepared(snapshot, docs=(), edits=()):
    projected = with_field_descriptions(snapshot, docs, edits)
    view = with_field_columns(projected)
    return next(c for c in view.tables[0].columns if c.name == COLUMN + ".level"), view


def test_dictionary_sources_match_the_visible_parent_and_version_and_yield_to_a_published_edit():
    raw = known()
    item, catalog = prepared(raw)
    assert item.description == "Physical catalog" and "(catalog)" in item.source_description
    assert intent.catalog(catalog)["tables"][0]["columns"][-1]["description"] == "Physical catalog"
    rev = revision([])
    binding = rev.context.bindings[0]
    binding.claim.description = dictionary("Document at measurement")
    published = apply_context(raw, rev)
    item, _ = prepared(published, [rev])
    assert item.description == "Document at measurement"
    assert f"{rev.id}/{binding.id}" in item.source_description
    # The pinned snapshot stays shareable across requests and across knowledge versions.
    assert not published.tables[0].columns[1]._field_descriptions
    assert prepared(raw)[0].description == "Physical catalog"
    assert (
        "(catalog)"
        in prepared(published, [rev.model_copy(update={"id": "stale"})])[0].source_description
    )

    parent = published.tables[0].columns[1]
    edit = {"kind": "column.update", "table": TABLE, "column": COLUMN}
    for words, expected in [(dictionary("A correction"), "A correction"), ("Removed", "")]:
        parent.description = words
        item, _ = prepared(published, [rev], [{**edit, "description": words}])
        assert item.description == expected
        assert "source-context" not in item.source_description
    parent.description = dictionary("Not the pinned document's words")
    assert not prepared(published, [rev])[0].description
    hidden = visible(published, DataScope(denied_columns=frozenset({f"{TABLE}.{COLUMN}"})))
    shown = with_field_columns(with_field_descriptions(hidden, [rev], []))
    assert not any(c.name.startswith(COLUMN) for c in shown.tables[0].columns)


def test_two_source_bindings_with_different_words_establish_no_field_description():
    raw, rev = known(), revision([])
    binding = rev.context.bindings[0]
    binding.claim.description = dictionary("First")
    other = binding.model_copy(deep=True)
    other.id = "other"
    other.claim.description = dictionary("Second")
    rev.context.bindings.append(other)
    assert not prepared(apply_context(raw, rev), [rev])[0].description
