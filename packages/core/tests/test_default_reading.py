"""A default-scope pick survives a change between the two host clarification paths."""

import sys
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.knowledge.model import ColumnKnowledge, Concept, ConceptBinding, TermRef
from core.query.answer import answer
from core.query.asker import asked_as_person
from core.query.default_filter import with_default_filters
from core.query.default_reading import applied, meanings, reading
from core.query.offered_options import shown
from core.query.outside_default import lifted, lifting, picks
from core.query.scope_choice import picked
from core.query.terms import term_from_option, term_from_text

sys.path.insert(0, str(Path(__file__).parent))
from test_chosen_relationship import Reads
from test_default_filter import DEVICES, ROWS, TICKETS, T, devices, every, knowing, ours
from test_query import FakeModel
from test_query_semantics import _ran, loaded

WHO = "user-scope-001"
QUESTION = f"I am {WHO}. 서비스 svc-x의 디바이스 수"


# The intent's reading of words asking every customer (stated_scopes).
ALL_CUSTOMERS = [every("고객사", "전체 고객사")]


def _query(known, asked_as, rows=ROWS, question=QUESTION, scopes=()):
    database = loaded(known, rows)
    ran = []

    def run_sql(_table, sql, *_checked, **_limits):
        ran.append(str(sql))
        rows = [
            [None if value is None else str(value) for value in row] for row in _ran(database, sql)
        ]
        return QueryResult(["n"], rows, 0)

    with asked_as_person(WHO):
        result = answer(
            question,
            known,
            client=FakeModel(
                devices(asked_as=asked_as, scopes=list(scopes)).model_dump(mode="json")
            ),
            model_id="fake",
            run_sql=run_sql,
            today=T,
        )
    database.close()
    return result, ran


@pytest.mark.parametrize("first_path", ["criteria", "rows"])
@pytest.mark.parametrize("next_path", ["criteria", "rows"])
@pytest.mark.parametrize(("choice", "expected"), [(0, "2"), (1, "4")])
def test_host_picks_keep_native_all_order_and_share_ours(first_path, next_path, choice, expected):
    known = knowing()
    first, _ = _query(known, WHO if first_path == "criteria" else "")
    assert first.status == "needs_clarification"
    assert first.clarification.term == WHO
    taught = term_from_option(
        first.clarification,
        first.clarification.options[choice],
        source="conversation:c1",
        added_by="alice",
    )
    known = apply_change(known, TermAdd(term=taught))
    result, ran = _query(known, WHO if next_path == "criteria" else "")
    assert result.status == "answered", result.message
    assert result.clarification is None
    assert result.rows == [[expected]]
    assert len(ran) == 1  # No second comparison query, and no second clarification.
    assert ("c-001" in ran[0]) is (choice == 0)


@pytest.mark.parametrize("path", ["criteria", "rows"])
@pytest.mark.parametrize("choice", [0, 1])
@pytest.mark.parametrize(
    "said", [("첫 번째요", "두 번째요"), ("The first", "The second one"), ("1つ目で", "2つ目で")]
)
def test_a_scope_taken_in_words_is_that_pick_and_what_is_clicked_after_it_is_the_newer(
    path, choice, said
):
    known, asked_as, by = knowing(), WHO if path == "criteria" else "", {"added_by": "alice"}
    asking = _query(known, asked_as)[0].clarification
    draft = {"meaning": "고른 범위", "agreed": shown(asking)[choice]}
    in_words = term_from_text(
        asking, said[choice], known, Reads(draft), "fake", source="conversation:c1", **by
    )
    other = term_from_option(asking, asking.options[1 - choice], source="conversation:c1", **by)
    # A word answered twice keeps both, the newer last (application question_terms).
    again = in_words.model_copy(update={"meaning": f"{in_words.meaning} · {other.meaning}"})
    for taught, expected in ((in_words, "24"[choice]), (again, "42"[choice])):
        result, ran = _query(apply_change(known, TermAdd(term=taught)), asked_as)
        assert (result.status, result.rows, len(ran)) == ("answered", [[expected]], 1)


def _taught(term, form, choice="all", **updates):
    return term.model_copy(
        update={
            "term": WHO,
            "meaning": meanings(WHO, term, "고객사", form)[choice],
            "refers": [],
            "default_filter": False,
            "source": "conversation:c1",
            **updates,
        }
    )


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("choice", ["ours", "all"])
def test_current_identity_is_required_before_a_saved_pick_is_read(form, choice):
    known = knowing()
    taught = _taught(known.terms[0], form, choice)
    known.terms.append(taught)
    with asked_as_person("userId-0999"):
        assert picks(known, "서비스 svc-x의 디바이스 수") == {}
    spec = with_default_filters(known, devices(asked_as="userId-0999"), "디바이스 수")
    assert picked(known, spec) is None


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("choice", ["ours", "all"])
@pytest.mark.parametrize("changed", ["text", "term", "source", "value"])
def test_a_label_or_similar_meaning_is_not_a_cross_path_decision(form, choice, changed):
    known = knowing()
    term = known.terms[0]
    taught = _taught(term, form, choice)
    if changed == "text":
        taught.meaning += " 그리고 다른 회사도"
    elif changed == "term":
        term = term.model_copy(update={"term": "다른 회사"})
        known.terms = [term]
    elif changed == "source":
        taught.source = "document:untrusted"
    else:
        # The 'all' form has no values: an invented extra value is not a host form.
        taught.meaning = taught.meaning.replace("기본 필터", "기본 필터(c-999)")
    foreign = "rows" if form == "criteria" else "criteria"
    assert reading(known, taught, term, "고객사", foreign) is None


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("choice", ["ours", "all"])
def test_customer_and_owner_refs_cannot_share_an_unqualified_legacy_pick(form, choice):
    known = knowing()
    owner = known.table(TICKETS)
    owner.columns = [
        column.model_copy(update={"name": "owner_id", "label": "소유자"})
        if column.name == "customer_id"
        else column
        for column in owner.columns
    ]
    term = ours(
        refers=[
            TermRef(table=DEVICES, column="customer_id", values=["c-001"]),
            TermRef(table=TICKETS, column="owner_id", values=["c-001"]),
        ]
    )
    known.terms = [term]
    taught = _taught(term, form, choice)
    foreign = "rows" if form == "criteria" else "criteria"
    assert reading(known, taught, term, "고객사", foreign) is None
    # The native reader remains compatible with its own historical replies.
    assert reading(known, taught, term, "고객사", form) == choice
    if form == "criteria":
        known.terms.append(taught)
        with asked_as_person(WHO):
            kept, notes = lifted(known, "디바이스 수")
        assert kept.terms[0].default_filter and notes == []


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("choice", ["ours", "all"])
@pytest.mark.parametrize("second_scope", ["other-issuer", ""])
def test_same_customer_label_does_not_bridge_different_identity_scopes(form, choice, second_scope):
    known = knowing()
    term = known.terms[0]
    known.concepts = [
        Concept(
            name="Customer",
            label="고객",
            bindings=[
                ConceptBinding(table=DEVICES, columns=["customer_id"], identity_scope="issuer-a"),
                ConceptBinding(table=TICKETS, columns=["customer_id"], identity_scope=second_scope),
            ],
        )
    ]
    taught = _taught(term, form, choice)
    foreign = "rows" if form == "criteria" else "criteria"
    assert reading(known, taught, term, "고객사", foreign) is None


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("choice", ["ours", "all"])
def test_only_keeping_the_default_is_shared_across_matching_identity_bindings(form, choice):
    known = knowing()
    term = known.terms[0]
    known.concepts = [
        Concept(
            name="Customer",
            label="고객",
            bindings=[
                ConceptBinding(table=table, columns=["customer_id"], identity_scope="issuer-a")
                for table in (DEVICES, TICKETS)
            ],
        )
    ]
    foreign = "rows" if form == "criteria" else "criteria"
    expected = choice
    assert reading(known, _taught(term, form, choice), term, "고객사", foreign) == expected


@pytest.mark.parametrize("change", ["not_default", "missing_column", "missing_table"])
def test_missing_or_inactive_default_refs_are_not_used_to_bridge(change):
    known = knowing()
    term = known.terms[0]
    taught = _taught(term, "criteria")
    if change == "not_default":
        term.default_filter = False
    elif change == "missing_column":
        term.refers[1].column = "missing"
    else:
        term.refers[1].table = "dw.missing"
    assert reading(known, taught, term, "고객사", "rows") is None


@pytest.mark.parametrize(
    "question",
    [
        "I am user-scope-0019. Count devices.",
        "I am xuser-scope-001. Count devices.",
        "user-scope-001_suffix 단말 수",
    ],
)
def test_a_shorter_saved_identity_never_selects_scope_for_another_id(question):
    known = knowing()
    known.terms.append(_taught(known.terms[0], "rows", "all"))
    with asked_as_person("user-scope-0019"):
        assert picks(known, question) == {}
        kept, notes = lifted(known, question)
    assert kept.terms[0].default_filter and notes == []


@pytest.mark.parametrize(
    "written",
    [
        "user-scope-001의 단말 수",
        "user-scope-001. Count devices.",
        "user-scope-001… 단말 수",
        "(user-scope-001) 단말 수",
    ],
)
def test_an_exact_identifier_keeps_its_choice_with_punctuation_or_korean_particle(written):
    known = knowing()
    known.terms.append(_taught(known.terms[0], "rows", "all"))
    assert picks(known, written) == {known.terms[0].term: "all"}


def _branched():
    known = knowing()
    known.table(DEVICES).columns.append(
        ColumnKnowledge(name="branch_id", type="string", role="identifier", label="지점")
    )
    branch = ours(refers=[TermRef(table=DEVICES, column="branch_id", values=["branch-a"])])
    branch = branch.model_copy(update={"term": "우리 지점"})
    known.terms.append(branch)
    rows = {
        **ROWS,
        DEVICES: [
            (*row, "branch-a" if row[0] in {"d1", "d3", "d4"} else "branch-b")
            for row in ROWS[DEVICES]
        ],
    }
    return known, branch, rows


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize(
    ("company", "branch_choice", "expected"),
    [
        ("ours", "ours", "1"),
        ("all", "ours", "2"),
        ("ours", "all", "2"),
        ("all", "all", "4"),
    ],
)
def test_two_host_decisions_for_same_identity_remain_independent(
    form, company, branch_choice, expected
):
    known, branch, rows = _branched()
    text = " · ".join(
        [
            meanings(WHO, known.terms[0], "고객사", form)[company],
            meanings(WHO, branch, "지점", form)[branch_choice],
        ]
    )
    known.terms.append(_taught(known.terms[0], form, meaning=text))
    result, ran = _query(known, WHO, rows)
    assert result.status == "answered", result.message
    assert result.rows == [[expected]] and len(ran) == 1
    assert ("c-001" in ran[0]) is (company == "ours")
    assert ("branch-a" in ran[0]) is (branch_choice == "ours")


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("ours", "all", "4"),
        ("all", "ours", "2"),
    ],
)
def test_latest_explicit_choice_for_one_default_wins_without_reasking(before, after, expected):
    known = knowing()
    term = known.terms[0]
    text = " · ".join(
        [
            meanings(WHO, term, "고객사", "rows")[before],
            meanings(WHO, term, "고객사", "criteria")[after],
        ]
    )
    known.terms.append(_taught(term, "criteria", meaning=text))
    result, ran = _query(known, WHO)
    assert result.status == "answered", result.message
    assert result.rows == [[expected]] and len(ran) == 1


@pytest.mark.parametrize(
    "affix", ["unrecognized · {}", "{} · unrecognized", "{} and everything else"]
)
def test_a_scope_sentence_embedded_in_free_text_is_never_applied(affix):
    known = knowing()
    term = known.terms[0]
    taught = _taught(term, "rows", "all")
    taught.meaning = affix.format(taught.meaning)
    known.terms.append(taught)
    assert picks(known, QUESTION) == {}


def test_literal_join_separator_in_a_registered_default_name_is_not_split():
    known, branch, _ = _branched()
    known.terms[0].term = "현재 · 회사"
    first = meanings(WHO, known.terms[0], "고객사", "rows")["ours"]
    second = meanings(WHO, branch, "지점", "criteria")["ours"]
    taught = _taught(known.terms[0], "rows", meaning=first + " · " + second)
    assert reading(known, taught, known.terms[0], "고객사", "rows") == "ours"
    assert reading(known, taught, branch, "지점", "criteria") == "ours"


def test_lifted_default_context_is_request_local_and_restored_after_failure():
    selected = knowing()
    selected.terms.append(_taught(selected.terms[0], "criteria", "all"))
    untouched = knowing()
    assert applied() is None
    with pytest.raises(RuntimeError), lifting(selected, QUESTION):
        outer = applied()
        assert outer.lifted == frozenset({"우리 회사"})
        with lifting(untouched, QUESTION):
            assert not applied().lifted
        assert applied() is outer
        raise RuntimeError("synthetic interruption")
    assert applied() is None
    result, _ = _query(untouched, WHO)
    assert result.status == "needs_clarification"


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("own_scope", ["우리 회사", "c-001 고객"])
def test_current_explicit_scope_overrides_a_previous_all_choice(form, own_scope):
    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    result, ran = _query(known, WHO, question=f"I am {WHO}. {own_scope}의 서비스 svc-x 단말 수")
    assert result.status == "answered", result.message
    assert result.rows == [["2"]] and len(ran) == 1
    assert "c-001" in ran[0]
    assert not any(
        note.code in {"scope.default_filter_chosen_all", "scope.default_filter_picked_all"}
        for note in result.notes
    )


def test_unrecognized_extra_clauses_do_not_suppress_an_unresolved_scope():
    known = knowing()
    taught = _taught(known.terms[0], "rows", "all")
    taught.meaning += " · apply this to every other owner too"
    known.terms.append(taught)
    result, _ = _query(known, WHO)
    assert result.status == "needs_clarification" and result.rows == []


def test_context_does_not_leak_between_interleaved_tasks():
    import asyncio

    selected = knowing()
    selected.terms.append(_taught(selected.terms[0], "rows", "all"))
    untouched = knowing()

    async def observe(known):
        with lifting(known, QUESTION):
            await asyncio.sleep(0)
            return applied().lifted

    async def run():
        return await asyncio.gather(observe(selected), observe(untouched))

    assert asyncio.run(run()) == [frozenset({"우리 회사"}), frozenset()]
    assert applied() is None


@pytest.mark.parametrize("suffix", ["-backup", "/secondary", ".other", "é", "별도"])
def test_the_current_identity_is_not_read_as_its_shorter_predecessor(suffix):
    known = knowing()
    known.terms.append(_taught(known.terms[0], "rows", "all"))
    current = WHO + suffix
    with asked_as_person(current):
        assert picks(known, f"I am {current}. Count devices.") == {}


@pytest.mark.parametrize("suffix", ["-backup", "/secondary", ".other", "@elsewhere", "=more"])
def test_an_identifier_extension_is_not_the_saved_lookup_value(suffix):
    known = knowing()
    known.terms.append(_taught(known.terms[0], "rows", "all"))
    assert picks(known, WHO + suffix + " 단말 수") == {}


@pytest.mark.parametrize(("count", "expected"), [(6, "ours"), (7, None)])
def test_host_joins_are_bounded_to_the_saved_reply_chain(count, expected):
    known = knowing()
    term = known.terms[0]
    text = " · ".join([meanings(WHO, term, "고객사", "rows")["ours"]] * count)
    taught = _taught(term, "rows", meaning=text)
    assert reading(known, taught, term, "고객사", "rows") == expected


@pytest.mark.parametrize("ambiguous", ["unaligned", "multiple-concepts"])
def test_unproven_cross_table_identity_cannot_bridge_an_all_choice(ambiguous):
    known = knowing()
    term = known.terms[0]
    bindings = [
        ConceptBinding(table=table, columns=["customer_id"], identity_scope="issuer-a")
        for table in (DEVICES, TICKETS)
    ]
    if ambiguous == "unaligned":
        bindings = [binding.model_copy(update={"aligned": False}) for binding in bindings]
    known.concepts = [Concept(name="Customer", label="고객", bindings=bindings)]
    if ambiguous == "multiple-concepts":
        known.concepts.append(Concept(name="Owner", label="소유자", bindings=bindings))
    assert reading(known, _taught(term, "criteria", "all"), term, "고객사", "rows") is None


@pytest.mark.parametrize("difference", ["project", "version", "new-decision"])
def test_nested_execution_uses_its_own_compound_decision_basis(difference):
    outer = knowing()
    outer.terms.append(_taught(outer.terms[0], "rows", "all"))
    inner, branch, _ = _branched()
    if difference == "project":
        inner.project_id = "another-synthetic-project"
    elif difference == "version":
        inner.version += 1
    text = " · ".join(
        [
            meanings(WHO, inner.terms[0], "고객사", "rows")["all"],
            meanings(WHO, branch, "지점", "rows")["all"],
        ]
    )
    inner.terms.append(_taught(inner.terms[0], "rows", meaning=text))
    with lifting(outer, QUESTION), lifting(inner, QUESTION) as (selected, _):
        assert not any(term.default_filter for term in selected.terms)
        assert applied().original is inner
    assert applied() is None


def test_two_distinct_definitions_with_the_same_name_cannot_bridge_a_legacy_choice():
    known = knowing()
    term = known.terms[0]
    other = term.model_copy(
        update={
            "refers": [TermRef(table=TICKETS, column="customer_id", values=["c-999"])],
        }
    )
    known.terms.append(other)
    assert reading(known, _taught(term, "criteria", "all"), term, "고객사", "rows") is None


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("model_identity", [True, False])
@pytest.mark.parametrize("nested", [True, False])
def test_original_own_scope_survives_rewritten_and_nested_selected_queries(
    form, model_identity, nested
):
    from core.query.service_choice import asked_by_person

    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    original = f"I am {WHO}. 우리 회사의 서비스 svc-x 단말 수를 알려줘."
    rewritten = f"I am {WHO}. 서비스 svc-x 단말 수"
    if nested:
        original += "\n서비스 svc-x의 등록 현황\n" + rewritten
    with asked_by_person(original):
        result, ran = _query(known, WHO if model_identity else "", question=rewritten)
    assert result.status == "answered" and result.rows == [["2"]]
    assert len(ran) == 1 and "c-001" in ran[0]


@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize(
    "quoted",
    [
        "“우리 회사” 기준으로 단말 수를 조회해 주세요.",
        "예전에 '우리 회사'라는 표현을 봤습니다. 지금 단말 수를 조회해 주세요.",
    ],
)
def test_quoted_original_scope_mentions_reask_instead_of_reusing_prior_all(form, quoted):
    from core.query.service_choice import asked_by_person

    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    with asked_by_person(f"I am {WHO}. {quoted}"):
        result, _ = _query(known, WHO)
    assert result.status == "needs_clarification" and result.rows == []


@pytest.mark.parametrize("form", ["criteria", "rows"])
def test_mixed_original_scopes_are_not_applied_globally_to_selected_children(form):
    from core.query.service_choice import asked_by_person

    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    original = f"I am {WHO}. 우리 회사의 현황과 전체 고객사의 단말 수를 각각 알려줘."
    # The intent reads every customer asked in the person's words (person_said).
    with asked_by_person(original):
        ambiguous, _ = _query(known, WHO, scopes=ALL_CUSTOMERS)
        all_rows, ran = _query(
            known,
            WHO,
            question=f"I am {WHO}. 전체 고객사의 서비스 svc-x 단말 수",
            scopes=ALL_CUSTOMERS,
        )
    assert ambiguous.status == "needs_clarification" and ambiguous.rows == []
    assert all_rows.status == "answered" and all_rows.rows == [["4"]]
    assert len(ran) == 1 and "c-001" not in ran[0]


@pytest.mark.parametrize("form", ["criteria", "rows"])
def test_selected_child_explicit_all_scope_wins_over_parent_own_phrase(form):
    from core.query.service_choice import asked_by_person

    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    with asked_by_person(f"I am {WHO}. 우리 회사의 현황을 확인해 주세요."):
        result, ran = _query(
            known,
            WHO,
            question=f"I am {WHO}. 전체 고객사의 서비스 svc-x 단말 수",
            scopes=ALL_CUSTOMERS,
        )
    assert result.status == "answered" and result.rows == [["4"]]
    assert len(ran) == 1 and "c-001" not in ran[0]


@pytest.mark.parametrize("saved", ["userId-4821", "AbC42+/==", "AbCdEfGhIjKlMnOpQrStUvWx"])
@pytest.mark.parametrize("form", ["criteria", "rows"])
@pytest.mark.parametrize("rewritten_as_saved", [True, False])
def test_case_distinct_opaque_id_never_reuses_prior_scope_choice(
    saved, form, rewritten_as_saved, monkeypatch
):
    from core.query.service_choice import asked_by_person

    monkeypatch.setattr(sys.modules[__name__], "WHO", saved)
    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    current = saved.swapcase()
    monkeypatch.setattr(sys.modules[__name__], "WHO", current)
    written = saved if rewritten_as_saved else current
    with asked_by_person(f"I am {current}. 서비스 svc-x 단말 수"):
        result, _ = _query(known, written, question=f"I am {written}. 서비스 svc-x 단말 수")
    assert result.status == "needs_clarification" and result.rows == []


@pytest.mark.parametrize("form", ["criteria", "rows"])
def test_original_exact_identity_anchors_a_model_case_rewrite(form):
    from core.query.service_choice import asked_by_person

    known = knowing()
    known.terms.append(_taught(known.terms[0], form, "all"))
    with asked_by_person(f"I am {WHO}. 서비스 svc-x 단말 수"):
        result, ran = _query(
            known, WHO.upper(), question=f"I am {WHO.upper()}. 서비스 svc-x 단말 수"
        )
    assert result.status == "answered" and result.rows == [["4"]]
    assert len(ran) == 1 and "c-001" not in ran[0]


def test_ordinary_role_prose_remains_case_insensitive():
    from core.query.default_reading import word_said

    assert word_said("Admin account", "ADMIN ACCOUNT")
