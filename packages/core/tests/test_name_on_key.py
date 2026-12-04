"""A name is shown beside a grouped column only where the column keys rows that name
belongs to (the table's key, or one another table joins to plainly): never beside an
attribute, and never a row's own name as its group's label (Synthea: '성별 환자 수'
showed a patient's name beside the gender). Synthetic, of the live shape."""

from datetime import date

from test_query import FakeModel
from test_query_semantics import column, join, on_duck, snapshot, table

from core.knowledge.model import CodeDomain
from core.query.answer import answer
from core.query.spec import Dimension, Measure, QuerySpec

PROVIDERS = table(
    "s.providers",
    [
        column("id", "string", "identifier"),
        column("name", "string", "attribute"),
        column("gender", "string", "dimension", code_domain="d.patients"),
        column("encounters", "bigint", "measure"),
    ],
    role="dimension", key_columns=["id"], key_verified=True,
    names={"id": "name", "gender": "city"},
)  # fmt: skip
PATIENTS = table(
    "s.patients",
    [
        column("id", "string", "identifier"),
        column("ssn", "string", "identifier"),
        column("gender", "string", "dimension", code_domain="d.providers"),
    ],
    role="dimension", key_columns=["id"], key_verified=True, names={"id": "ssn", "gender": "ssn"},
)  # fmt: skip
# The two conditional joins and code lists the analysis made of them.
TO_PROVIDERS = join("s.patients", "s.providers", ("gender", "gender")).model_copy(
    update={"parent_conditions": [("encounters", "125")]}
)
TO_PATIENTS = join("s.providers", "s.patients", ("gender", "gender")).model_copy(
    update={"parent_conditions": [("ssn", "999-72-2545")]}
)
DOMAINS = [
    CodeDomain(
        id="d.providers", table="s.providers", code_column="gender", label_column="name",
        conditions=[("encounters", "125")],
        values={"F": "Margrett284 Davis923", "M": "Otha286 Roberts511"},
    ),
    CodeDomain(
        id="d.patients", table="s.patients", code_column="gender", label_column="ssn",
        conditions=[("ssn", "999-72-2545")], values={"F": "999-72-2545"},
    ),
]  # fmt: skip
KNOWN = snapshot([PROVIDERS, PATIENTS], [TO_PROVIDERS, TO_PATIENTS]).model_copy(
    update={"code_domains": DOMAINS}
)
ROWS = {
    "s.patients": [("x1", "s1", "F"), ("x2", "s2", "F"), ("x3", "s3", "M")],
    "s.providers": [
        ("p1", "Margrett284 Davis923", "F", 125),
        ("p2", "Otha286 Roberts511", "M", 125),
    ],
}


def asked(by_table: str, label: str):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=by_table, column="id", aggregation="count_distinct", label="수")],
        dimensions=[Dimension(table=by_table, column="gender", label=label)],
    )
    return answer(
        f"{label}별 수", KNOWN, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=on_duck(KNOWN, ROWS), today=date(2026, 10, 22),
    )  # fmt: skip


def test_an_attribute_grouped_by_shows_no_rows_name_beside_it():
    result = asked("s.patients", "성별")
    assert result.status == "answered", result.message
    assert result.columns == ["성별", "수"]
    assert sorted(map(tuple, result.rows)) == [("F", "2"), ("M", "1")]
    assert asked("s.providers", "성별").columns == ["성별", "수"]


def test_a_key_another_table_joins_plainly_keeps_its_name():
    from core.query.plan.resolve_fields import naming_domain

    assert not naming_domain(KNOWN, "d.providers") and not naming_domain(KNOWN, "d.patients")
    codes = table(
        "s.codes",
        [column("code", "string", "code"), column("label", "string", "attribute")],
        role="dictionary",
    )
    listed = CodeDomain(id="d.codes", table="s.codes", code_column="code", label_column="label")
    known = KNOWN.model_copy(
        update={"tables": [*KNOWN.tables, codes], "code_domains": [*DOMAINS, listed]}
    )
    assert naming_domain(known, "d.codes")


def test_a_name_asked_as_its_own_column_is_not_shown_again_beside_its_key():
    def by(*dimensions):
        spec = QuerySpec(
            answerable=True,
            measures=[
                Measure(table="s.providers", column="encounters", aggregation="sum", label="진료")
            ],
            dimensions=[Dimension(table="s.providers", column=c, label=n) for c, n in dimensions],
        )
        return answer(
            "제공자별 진료", KNOWN, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
            run_sql=on_duck(KNOWN, ROWS), today=date(2026, 10, 22),
        )  # fmt: skip

    # The key alone: its name beside it.
    assert by(("id", "제공자")).columns == ["제공자", "제공자 이름", "진료"]
    # Its name asked too: shown once, where it was asked.
    asked = by(("id", "제공자"), ("name", "제공자명"))
    assert asked.status == "answered", asked.message
    assert asked.columns == ["제공자", "제공자명", "진료"]
    assert sorted(map(tuple, asked.rows)) == [
        ("p1", "Margrett284 Davis923", "125"),
        ("p2", "Otha286 Roberts511", "125"),
    ]
