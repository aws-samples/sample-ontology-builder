from knoria_core.query.evaluate import result_digest
from knoria_core.query.spec import QuerySpec, spec_hash


def spec(**more):
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [{"metric": "db.t.rows", "label": "건수"}], **more}
    )


def test_a_spec_s_hash_is_its_content_whatever_its_key_order_or_defaults_said():
    written = spec()
    # The same spec read back from JSON with its keys in another order, and its defaults
    # spelled out: one hash.
    dumped = written.model_dump(mode="json")
    reordered = QuerySpec.model_validate(dict(reversed(list(dumped.items()))))
    assert spec_hash(reordered) == spec_hash(written)
    assert len(spec_hash(written)) == 16
    assert spec_hash(spec(offset=3)) != spec_hash(written)


def test_a_result_digest_is_its_rows_as_a_multiset_of_normalized_values():
    rows = [["2026-09-01", "3"], ["2026-09-02", "4.0"]]
    assert result_digest(rows) == result_digest([["2026-09-02", "4"], ["2026-09-01", "3.000"]])
    assert result_digest(rows) != result_digest(rows[:1])
    assert result_digest([]) == result_digest([])
