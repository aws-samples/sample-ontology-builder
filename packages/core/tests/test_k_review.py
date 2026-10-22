"""Evaluation K review (2026-10-22): a family's copies read together for a field's names,
an early metric ask narrowed to the words said, an ask whose readings agree answered,
and a literal value never rewritten in a question back. Synthetic tables only."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_name_collisions import ALL, ON, known
from test_query import FakeModel
from test_service_choice import _bare, _with
from test_table_families import columns

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, TermKnowledge, TermRef
from core.query.answer import answer
from core.query.metric_choice import metric_asked
from core.query.service_choice import _carries, asked_by_person
from core.query.shown_reason import shown_clarification
from core.query.spec import Clarification, Measure, Option, QuerySpec


def test_a_family_s_copies_read_together_name_the_field_another_service_holds():
    """Fix 5: the EU copy's synonyms miss what the US copy's say; read together they meet
    the other service's field (no false "only this service has it")."""
    ping = ColumnKnowledge(name="serverpingtime", type="date", role="attribute")

    def copy(region: str, synonyms: list[str]):
        return _bare(f"delta{region}", ping.model_copy(update={"synonyms": synonyms})).model_copy(
            update={
                "id": f"dw.delta_devices_{region}", "name": f"delta_devices_{region}",
                "columns": [
                    *columns(20),
                    ping.model_copy(update={"synonyms": synonyms}),
                ],
            }
        )  # fmt: skip

    beat = ColumnKnowledge(
        name="lastheartbeattime", type="timestamp", role="attribute", synonyms=["마지막 접속"]
    )
    known_ = _with(copy("eu", ["마지막 핑"]), copy("us", ["마지막 접속"]), _bare("echo", beat))
    assert _carries(known_, "dw.delta_devices_eu", "serverpingtime", "dw.echo_devices")
    assert _carries(known_, "dw.echo_devices", "lastheartbeattime", "dw.delta_devices_eu")


def test_an_early_metric_ask_counts_the_word_only_as_said_alone():
    """Fix 6: the collision word inside a longer phrase naming a metric of its own, or
    after a word the knowledge names fields by and neither member has, is not asked
    before the spec; said alone it is, as before."""
    assert metric_asked(known(ON, ALL), "지난주 등록 기기 몇 대야?") is not None
    reported = ON.model_copy(
        update={"id": "d.gadget.reported", "label": "보고 등록 기기 수", "synonyms": []}
    )
    longer = known(ON, ALL, reported)
    assert metric_asked(longer, "보고 등록 기기 수 몇 대야?") is None
    worded = known(ON, ALL)
    gadget = worded.table("d.gadget")
    labelled = gadget.model_copy(
        update={
            "columns": [
                *gadget.columns,
                ColumnKnowledge(name="rp", type="string", role="other", label="보고 상태"),
            ]
        }
    )
    worded = worded.model_copy(
        update={"tables": [labelled if t.id == gadget.id else t for t in worded.tables]}
    )
    assert metric_asked(worded, "적용 결과 보고 등록 기기 몇 대야?") is None
    assert metric_asked(worded, "미등록 기기 몇 대") is None  # inside another word


def test_an_early_metric_ask_keeps_the_service_the_person_named():
    """Fix 6: a part asked apart lost the service; the person's words narrow the members
    to that service's (none here: the spec decides)."""
    service = TermKnowledge(
        term="KC", meaning="자료가 컬렉션을 묶은 서비스 이름: KC",
        refers=[TermRef(table="d.signup")], source="source-context:s:1", added_by="c",
        added_at=datetime.now(UTC),
    )  # fmt: skip
    with_kc = known(ON, ALL, terms=[service])
    assert metric_asked(with_kc, "등록 기기 몇 대야?") is not None
    with asked_by_person("KC 등록 성공률과 등록 기기 몇 대야?"):
        assert metric_asked(with_kc, "등록 기기 몇 대야?") is None


class Readings(FakeModel):
    """Asks back which reading of "쓰는 기기" until the request carries a reading."""

    def __init__(self) -> None:
        super().__init__({})
        self.asked = {
            "answerable": False,
            "clarify": {
                "kind": "choice", "term": "쓰는 기기", "question": "어느 뜻인가요?",
                "options": [
                    {"label": "켜진 기기", "meaning": "켜진 기기로 읽음"},
                    {"label": "등록된 기기", "meaning": "등록된 기기로 읽음"},
                ],
            },
        }  # fmt: skip
        self.read = QuerySpec(
            answerable=True, measures=[Measure(metric=ALL.id, label="기기 수")]
        ).model_dump(mode="json")

    def converse(self, **request):
        self.spec = self.read if "읽음" in str(request["messages"]) else self.asked
        return super().converse(**request)


def test_an_ask_no_spec_edit_reads_is_asked_with_no_run_at_all():
    """L-review fix 3: a question back whose spec has no figure to edit is asked, with
    no model call past its own and no query (never a full answer per reading)."""
    model = Readings()
    ran: list[str] = []
    got = answer(
        "쓰는 기기 몇 대야", known(ON, ALL), client=model, model_id="m",
        run_sql=lambda *a: ran.append(a[1]) or QueryResult(["m0"], [["30"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "needs_clarification" and len(model.calls) == 1 and ran == []


def test_a_literal_value_in_a_question_back_is_never_rewritten():
    """Display: "license-name-0002" stays as written, beside names said by labels."""
    known_ = known(ON, ALL)
    gadget = known_.table("d.gadget")
    named = gadget.model_copy(
        update={
            "columns": [
                *gadget.columns,
                ColumnKnowledge(name="license", type="string", role="other", label="라이선스"),
                ColumnKnowledge(name="name", type="string", role="other", label="라이선스 이름"),
            ]
        }
    )
    known_ = known_.model_copy(update={"tables": [named]})
    asked = Clarification(
        kind="choice", term="지역", question="license-name-0002는 어느 지역의 license인가요?",
        options=[Option(label="EU", refers=[TermRef(table="d.gadget")])],
    )  # fmt: skip
    shown = shown_clarification(asked, QuerySpec(answerable=False), known_)
    assert "license-name-0002" in shown.question and "라이선스-" not in shown.question


class Asks(FakeModel):
    """Asks back with a spec of its own reading and two readings, each a metric."""

    def __init__(self, options: list[dict]) -> None:
        super().__init__(
            {
                "answerable": False,
                "measures": [{"metric": ALL.id, "label": "기기 수"}],
                "clarify": {
                    "kind": "choice", "term": "쓰는 기기", "question": "어느 뜻인가요?",
                    "options": options,
                },
            }
        )  # fmt: skip


def test_readings_a_spec_edit_says_are_compared_with_no_model_call_and_logged(caplog):
    """Bounded fix 7: a reading naming another metric is the spec with that metric,
    compiled and run directly: one model call in all, logged with its time."""
    model = Asks(
        [
            {"label": "켜진 기기", "meaning": f"켜진 기기({ON.id})"},
            {"label": "등록된 기기", "meaning": f"등록된 기기({ALL.id})"},
        ]
    )
    with caplog.at_level("INFO", logger="core.query.answer"):
        got = answer(
            "쓰는 기기 몇 대야", known(ON, ALL), client=model, model_id="m",
            run_sql=lambda *a: QueryResult(["m0"], [["30"]], 0), today=date(2026, 7, 30),
        )  # fmt: skip
    assert got.status == "answered" and "clarify.options_agree" in {n.code for n in got.notes}
    assert len(model.calls) == 1
    [logged] = [r.getMessage() for r in caplog.records if "clarify.options_compared" in r.message]
    assert "edited=2 outcome=agree" in logged and "elapsed_ms=" in logged
    # Readings that differ: asked, still with no model call past the first.
    model = Asks(
        [
            {"label": "켜진 기기", "meaning": f"켜진 기기({ON.id})"},
            {"label": "등록된 기기", "meaning": f"등록된 기기({ALL.id})"},
        ]
    )
    counts = iter([["1"], ["2"]])
    apart = answer(
        "쓰는 기기 몇 대야", known(ON, ALL), client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [next(counts)], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert apart.status == "needs_clarification" and len(model.calls) == 1


def _regions() -> object:
    snapshot = known(ON, ALL)
    gadget = snapshot.table("d.gadget")
    region = ColumnKnowledge(name="region", type="string", role="code", values=["EU", "US"])
    return snapshot.model_copy(
        update={
            "tables": [
                gadget.model_copy(update={"columns": [*gadget.columns, region]})
                if t.id == gadget.id
                else t
                for t in snapshot.tables
            ]
        }
    )


def test_a_reading_s_metric_and_its_conditions_are_compared_together():
    """Review 2c55ed332 F3: an option naming a metric and a region keeps the region: EU 10
    and US 20 differ, asked back (never "agree" on the metric alone)."""
    model = Asks(
        [
            {
                "label": region, "meaning": f"{ALL.id} in {region}",
                "refers": [{"table": "d.gadget", "column": "region", "values": [region]}],
            }
            for region in ("EU", "US")
        ]
    )  # fmt: skip
    sqls: list[str] = []

    def by_region(*args):
        sqls.append(str(args[1]))
        value = "10" if "'EU'" in sqls[-1] else "20" if "'US'" in sqls[-1] else "30"
        return QueryResult(["m0"], [[value]], 0)

    got = answer(
        "쓰는 기기 몇 대야", _regions(), client=model, model_id="m", run_sql=by_region,
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "needs_clarification"
    assert any("'EU'" in q for q in sqls) and any("'US'" in q for q in sqls)


def test_readings_whose_rows_were_cut_to_what_is_shown_are_never_judged_the_same():
    """Review 2c55ed332 F4: the first rows shown alike say nothing of the rest: asked."""
    model = Asks(
        [
            {"label": "켜진 기기", "meaning": f"켜진 기기({ON.id})"},
            {"label": "등록된 기기", "meaning": f"등록된 기기({ALL.id})"},
        ]
    )
    model.spec["dimensions"] = [{"table": "d.gadget", "column": "gadget_id", "label": "기기"}]

    def many(*args):
        tail = "on" if "'on'" in str(args[1]) else "all"
        rows = [[f"id-{i:04}", "1"] for i in range(1000)] + [[f"id-{tail}", "1"]]
        return QueryResult(["d0", "m0"], rows, 0)

    got = answer(
        "쓰는 기기 몇 대야", known(ON, ALL), client=model, model_id="m", run_sql=many,
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "needs_clarification"
