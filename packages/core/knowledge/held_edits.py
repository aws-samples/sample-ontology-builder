"""A person's edit the source changed under, found after a re-analysis replays the edits
(edit.replay): what a person is told and asked, never decided for them.

Two kinds:

- basis: a value's meaning or a column's no-value marker, decided on the column's source
  evidence (no_value_basis: its type and source description, where it is). Replayed on a
  column whose evidence is now otherwise, the decision is not applied ([value.
  basis_changed], [no_value.basis_changed]); here it is said with the evidence before and
  now, and the decision restated on the evidence now (`change`): adopted, it is applied
  again as it was; rejected, it is dropped. One a person decided again since, on the
  evidence now, is not asked.
- values: an edit naming a column's values (a term's refers, the code labels of a
  document's definition a term was adopted from, a person's metric filter) carries no
  basis and is replayed whatever the column now holds. A column's listed values are those
  of its profile's sample, of one pinned partition (assemble._observed_values): a value
  missing from them is gone only from a table read whole (no partition, no more rows than
  one sample: `read_whole`). Such a value the column listed before and lists no more, or a
  column gone from a table still read, is said. `change` is the edit without those values
  (adopted, they are dropped; rejected, the edit stays as it is); where that would leave a
  refer or a filter naming no value (a refund count turned into a count of everything),
  there is no such change: the card says the edit names nothing now, and its change keeps
  the item as it is, for a person to fix it.

Each is keyed by what it is about and what it found (`key`), so the same finding of two
analyses is one; `still_held` says whether the knowledge now still shows it. A card's
change is made again from the knowledge it is adopted on (`rebuilt`), and refused where
its item changed since it was found (`item`).
"""

from typing import Any, Literal

from pydantic import BaseModel

from core.analysis.profile import SAMPLE_ROWS
from core.knowledge.edit import (
    Change,
    ColumnUpdate,
    EditError,
    MetricUpdate,
    TermAdd,
    TermUpdate,
    apply_change,
    no_value_basis,
)
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.proposal_identity import fingerprint

Code = Literal["value.basis_changed", "no_value.basis_changed", "values.gone"]
# What a person's choice does, as the card says it (adopting its change, or rejecting it).
AGAIN, DROP = "그대로 다시 적용", "버리기"
_MEANINGS = {
    "missing": "값 없음",
    "valid_code": "유효한 코드",
    "unknown": "알 수 없음",
    "not_collected": "수집하지 않음",
    "not_applicable": "해당 없음",
}
# How much of a source description a card quotes.
QUOTED = 80
# The operators of a filter naming values.
_VALUED = frozenset({"=", "!=", "in", "not in"})


class HeldEdit(BaseModel):
    key: str
    code: Code
    # The recorded edit it is about (basis), or the item whose values are gone (values).
    edit: dict[str, Any]
    target: str
    table: str
    column: str
    values: list[str] = []
    question: str
    reason: str
    alternatives: list[str]
    # The change a person adopts (Change, as dumped): the edit applied again, the item
    # without the values gone, or (`empties`) the item as it is.
    change: dict[str, Any]
    # The values gone would leave a refer or a filter naming none: nothing is dropped.
    empties: bool = False
    # The item it is about as it was found (item_print): adopted on an item since
    # changed, its change is refused.
    item: str = ""


def _resolved(snapshot: KnowledgeSnapshot | None, table_id: str):
    if snapshot is None:
        return None
    table_id = snapshot.table_aliases.get(table_id, table_id)
    return next((t for t in snapshot.tables if t.id == table_id), None)


def _table_id(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    table = _resolved(snapshot, table_id)
    return table.id if table is not None else table_id


def _column(table: TableKnowledge | None, name: str) -> ColumnKnowledge | None:
    if table is None:
        return None
    return next((c for c in table.columns if c.name == name), None)


def _shown(table: TableKnowledge, column: str) -> str:
    return f"{table.label or table.name}.{column}"


def _quoted(text: str | None) -> str:
    text = (text or "").strip()
    return f"'{text[:QUOTED]}{'…' if len(text) > QUOTED else ''}'" if text else "(없음)"


def read_whole(table: TableKnowledge) -> bool:
    """Whether the profile read every row of the table: no partition pinned, and no more
    rows than one sample (profile.sample_percent: 100). Only then is a value its listed
    values lack absent from the data, not from one partition's sample."""
    return (
        not table.temporal_partition_keys
        and not table.latest_partition
        and table.rows is not None
        and table.rows <= SAMPLE_ROWS
    )


def _evidence_moved(before: ColumnKnowledge | None, now: ColumnKnowledge) -> str:
    """What of the column's evidence differs, before and now, in words."""
    if before is None:
        return "원천 정의나 컬럼 구조가 달라졌습니다"
    said = []
    if before.type != now.type:
        said.append(f"타입 {before.type} → {now.type}")
    if (before.source_description or "") != (now.source_description or ""):
        said.append(
            f"원천 설명 {_quoted(before.source_description)} → {_quoted(now.source_description)}"
        )
    return ", ".join(said) or "원천 위치(소스, 데이터베이스, 테이블 이름)가 달라졌습니다"


def _decided_values(raw: dict[str, Any]) -> set[str]:
    decision = raw.get("value_decision") or {}
    return {
        v
        for v in (
            decision.get("value"),
            raw.get("no_value_marker"),
            raw.get("declined_no_value_marker"),
        )
        if v is not None
    }


def _recorded_basis(raw: dict[str, Any]) -> str | None:
    decision = raw.get("value_decision") or {}
    return decision.get("basis") or raw.get("no_value_basis")


def _what(raw: dict[str, Any]) -> str:
    decision = raw.get("value_decision")
    if decision:
        meaning = _MEANINGS.get(decision.get("meaning", ""), decision.get("meaning", ""))
        return f"값 '{decision.get('value')}'을(를) '{meaning}'(으)로 본 결정"
    if raw.get("no_value_marker") is not None:
        return f"값 '{raw['no_value_marker']}'을(를) 값 없음으로 본 결정"
    return f"값 '{raw.get('declined_no_value_marker')}'을(를) 값 없음으로 보지 않은 결정"


def _column_print(table: TableKnowledge, column: ColumnKnowledge) -> str:
    """A column as people's decisions on it leave it, and the evidence it is read on."""
    return fingerprint(
        [
            table.id,
            column.model_dump(
                mode="json",
                include={
                    "name",
                    "label",
                    "description",
                    "synonyms",
                    "lifecycle",
                    "no_value_marker",
                    "declined_no_value_markers",
                    "value_decisions",
                },
            ),
            no_value_basis(table, column),
        ]
    )


def _again(raw: dict[str, Any], now: str) -> ColumnUpdate:
    again = dict(raw)
    if raw.get("no_value_basis"):
        again["no_value_basis"] = now
    if raw.get("value_decision"):
        again["value_decision"] = {**raw["value_decision"], "basis": now}
    return ColumnUpdate.model_validate(again)


def _held_basis(snapshot: KnowledgeSnapshot, index: int, source_id: str | None):
    """Of `snapshot.edits[index]`: (its table, column, basis now) where it is a decision
    its column's evidence now does not bear and no later edit decided again; else None."""
    edits = snapshot.edits
    raw = edits[index]
    recorded = _recorded_basis(raw)
    if raw.get("kind") != "column.update" or not recorded:
        return None
    table = _resolved(snapshot, str(raw.get("table", "")))
    column = _column(table, str(raw.get("column", "")))
    if table is None or column is None or (source_id and table.source_id != source_id):
        return None
    now = no_value_basis(table, column)
    if recorded == now:
        return None
    values = _decided_values(raw)
    # Decided again since, on the evidence now: nothing is held.
    if any(
        later.get("kind") == "column.update"
        and _table_id(snapshot, str(later.get("table", ""))) == table.id
        and later.get("column") == column.name
        and _recorded_basis(later) == now
        and values <= _decided_values(later)
        for later in edits[index + 1 :]
    ):
        return None
    return table, column, now


def basis_held(
    snapshot: KnowledgeSnapshot,
    before: KnowledgeSnapshot | None = None,
    source_id: str | None = None,
) -> list[HeldEdit]:
    """The value and no-value decisions of `snapshot.edits` its replay did not apply for
    their column's evidence now (module doc), of the tables of `source_id` (all: None).
    `before`: the knowledge the analysis was made over, whose column says the evidence the
    decision was made on."""
    found: dict[str, HeldEdit] = {}
    for index, raw in enumerate(snapshot.edits):
        held = _held_basis(snapshot, index, source_id)
        if held is None:
            continue
        table, column, now = held
        change = _again(raw, now)
        code: Code = (
            "value.basis_changed" if raw.get("value_decision") else "no_value.basis_changed"
        )
        shown = _shown(table, column.name)
        moved = _evidence_moved(_column(_resolved(before, table.id), column.name), column)
        reason = (
            f"{shown}의 {_what(raw)}은(는) 다시 분석할 때 적용하지 않았습니다. "
            f"결정할 때와 원천이 달라졌습니다: {moved}. "
            f"이 후보를 채택하면 지금 원천에 그대로 다시 적용하고({AGAIN}), "
            f"거절하면 이 결정을 버립니다({DROP})."
        )
        try:
            apply_change(snapshot, change)
        except EditError as error:
            reason += f" 지금 그대로 적용하면 거절됩니다: {error}"
        key = fingerprint(["held-edit", code, raw, now])
        found[key] = HeldEdit(
            key=key,
            code=code,
            edit=raw,
            target=f"{table.id}.{column.name}",
            table=table.id,
            column=column.name,
            values=sorted(_decided_values(raw)),
            question=f"{shown}: 원천이 바뀌어 적용하지 않은 결정을 다시 적용할까요?",
            reason=reason,
            alternatives=[f"{AGAIN} (채택)", f"{DROP} (거절)"],
            change=change.model_dump(mode="json"),
            item=_column_print(table, column),
        )
    return list(found.values())


# What names a column's values: (kind, target, table, column, value).
Named = tuple[Literal["term", "code_label", "metric"], str, str, str, str]


def _named(snapshot: KnowledgeSnapshot) -> list[Named]:
    """The column values people's edits name (module doc): a term's refers (a term defined
    by a structure names them through it, not apart), the code labels of the document's
    definition a term was adopted from, and the filters of the metrics a person added or
    edited the filters of."""
    found: list[Named] = []
    for term in snapshot.terms:
        if term.structure is None:
            for ref in term.refers:
                if ref.table and ref.column:
                    found += [("term", term.term, ref.table, ref.column, v) for v in ref.values]
        structure = (term.document_definition or {}).get("structure") or {}
        for label in structure.get("code_labels") or []:
            if label.get("table") and label.get("column") and label.get("value") is not None:
                found.append(
                    ("code_label", term.term, label["table"], label["column"], str(label["value"]))
                )
    edited = set()
    for raw in snapshot.edits:
        if raw.get("kind") == "metric.update" and raw.get("filters") is not None:
            edited.add(("id", str(raw.get("metric"))))
        elif raw.get("kind") == "metric.add" and (raw.get("definition") or {}).get("filters"):
            edited.add(("name", f"{raw.get('table')}|{raw.get('name')}"))
    for metric in snapshot.metrics:
        if ("id", metric.id) not in edited and (
            "name",
            f"{metric.table}|{metric.name}",
        ) not in edited:
            continue
        for f in metric.filters:
            if f.op not in _VALUED:
                continue
            values = f.value if isinstance(f.value, list) else [f.value]
            found += [("metric", metric.id, metric.table, f.column, str(v)) for v in values]
    return found


def _absent(snapshot: KnowledgeSnapshot, table_id: str, column: str, value: str) -> bool:
    """Whether the data now does not hold `value` in the column, as far as the knowledge
    can tell: the column gone from a table still read, or a table read whole whose listed
    values lack it."""
    table = _resolved(snapshot, table_id)
    if table is None:
        return False  # a table not read this time: nothing is known of it now
    now = _column(table, column)
    if now is None:
        return True
    return read_whole(table) and bool(now.values) and value not in now.values


def _gone(
    snapshot: KnowledgeSnapshot, before: KnowledgeSnapshot, table_id: str, column: str, value: str
) -> bool:
    """Whether the column no longer holds `value` that it held (listed before)."""
    if not _absent(snapshot, table_id, column, value):
        return False
    then = _column(_resolved(before, table_id), column)
    if then is None:
        return False
    table = _resolved(snapshot, table_id)
    return _column(table, column) is None or value in then.values


def _item(snapshot: KnowledgeSnapshot, kind: str, target: str):
    if kind == "metric":
        return next((m for m in snapshot.metrics if m.id == target), None)
    return next((t for t in snapshot.terms if t.term == target), None)


def item_print(snapshot: KnowledgeSnapshot, held: HeldEdit) -> str:
    """The item `held` is about as `snapshot` holds it ("" when it holds none)."""
    if held.code != "values.gone":
        table = _resolved(snapshot, held.table)
        column = _column(table, held.column)
        return _column_print(table, column) if table and column else ""
    item = _item(snapshot, str(held.edit.get("kind")), held.target)
    return fingerprint(item.model_dump(mode="json", exclude={"i18n"})) if item else ""


def _without(
    snapshot: KnowledgeSnapshot, kind: str, target: str, table: str, column: str, gone: set[str]
) -> tuple[Change, bool]:
    """The change dropping `gone` of the column from the item (module doc), and whether a
    refer or a filter would name no value then: if so, the item as it is (no change)."""
    if kind == "term":
        term = next(t for t in snapshot.terms if t.term == target)
        refers = []
        for ref in term.refers:
            if _table_id(snapshot, ref.table or "") == table and ref.column == column:
                kept = [v for v in ref.values if v not in gone]
                if not kept:
                    return TermUpdate(term=term.term, refers=term.refers), True
                ref = ref.model_copy(update={"values": kept})
            refers.append(ref)
        return TermUpdate(term=term.term, refers=refers), False
    if kind == "code_label":
        # A code's name dropped narrows nothing an answer counts: dropped, however many.
        term = next(t for t in snapshot.terms if t.term == target)
        definition = dict(term.document_definition or {})
        structure = dict(definition.get("structure") or {})
        structure["code_labels"] = [
            c
            for c in structure.get("code_labels") or []
            if not (
                _table_id(snapshot, str(c.get("table", ""))) == table
                and c.get("column") == column
                and str(c.get("value")) in gone
            )
        ]
        definition["structure"] = structure
        return TermAdd(term=term.model_copy(update={"document_definition": definition})), False
    metric = next(m for m in snapshot.metrics if m.id == target)
    filters = []
    for f in metric.filters:
        if f.column == column and f.op in _VALUED:
            values = f.value if isinstance(f.value, list) else [f.value]
            kept = [v for v in values if str(v) not in gone]
            if not kept:
                return MetricUpdate(metric=metric.id, filters=metric.filters), True
            f = f.model_copy(update={"value": kept if isinstance(f.value, list) else kept[0]})
        filters.append(f)
    return MetricUpdate(metric=metric.id, filters=filters), False


def _values_card(
    snapshot: KnowledgeSnapshot, kind: str, target: str, table: TableKnowledge, column: str,
    gone: list[str],
) -> HeldEdit:  # fmt: skip
    shown = _shown(table, column)
    listed = ", ".join(f"'{v}'" for v in gone)
    metric = next((m.label or m.name for m in snapshot.metrics if m.id == target), target)
    what = {
        "term": f"용어 '{target}'이(가) 가리키는",
        "code_label": f"용어 '{target}'의 문서 정의가 이름을 붙인",
        "metric": f"지표 '{metric}'의 필터",
    }[kind]
    said = (
        f"{shown} 컬럼이 새로 분석한 데이터에 없습니다"
        if _column(table, column) is None
        else f"{shown}의 값 {listed}이(가) 이전 분석에는 있었고 새로 분석한 데이터에는 없습니다"
    )
    change, empties = _without(snapshot, kind, target, table.id, column, set(gone))
    if empties:
        question = (
            f"{what} 값 {listed}이(가) 원천에서 사라져, 이 수정은 이제 아무것도 가리키지 "
            "않습니다. 사람이 정해야 합니다."
        )
        reason = (
            f"{said}. 사라진 값을 빼면 조건이 없어져 모든 행을 세게 되므로 빼지 않았습니다. "
            "이 후보는 항목을 바꾸지 않습니다(채택해도 그대로 둡니다). 지식 편집에서 이 "
            "항목이 가리킬 값을 직접 고치거나 항목을 지우세요."
        )
        alternatives = ["그대로 두기 (채택해도 바꾸지 않음)", "지식 편집에서 직접 고치기"]
    else:
        question = f"{what} 값 {listed}이(가) 원천에서 사라졌습니다. 그 값을 뺄까요?"
        reason = (
            f"{said}. 사람이 정한 이 수정은 다시 분석할 때 그대로 적용되어, 지금은 없는 "
            f"값을 가리킵니다. 이 후보를 거절하면 그대로 다시 적용한 채로 두고({AGAIN}), "
            f"채택하면 사라진 값을 뺍니다({DROP})."
        )
        alternatives = [f"{AGAIN} (거절)", f"{DROP}: 사라진 값을 뺌 (채택)"]
    item = _item(snapshot, kind, target)
    return HeldEdit(
        key=fingerprint(["held-edit", "values.gone", kind, target, table.id, column, sorted(gone)]),
        code="values.gone",
        edit={"kind": kind, "target": target},
        target=target,
        table=table.id,
        column=column,
        values=gone,
        question=question,
        reason=reason,
        alternatives=alternatives,
        change=change.model_dump(mode="json"),
        empties=empties,
        item=fingerprint(item.model_dump(mode="json", exclude={"i18n"})) if item else "",
    )


def _of_source(snapshot: KnowledgeSnapshot, source_id: str | None) -> list[Named]:
    return [
        named
        for named in _named(snapshot)
        if (table := _resolved(snapshot, named[2])) is not None
        and (not source_id or table.source_id == source_id)
    ]


def values_held(
    snapshot: KnowledgeSnapshot,
    before: KnowledgeSnapshot | None,
    source_id: str | None = None,
) -> list[HeldEdit]:
    """The items whose people's edits name values the source no longer holds (module doc),
    of the tables of `source_id` (all: None): one a column."""
    if before is None:
        return []  # nothing says what the column held before
    grouped: dict[tuple[str, str, str, str], list[str]] = {}
    for kind, target, table_id, column, value in _of_source(snapshot, source_id):
        table_id = _table_id(snapshot, table_id)
        if _gone(snapshot, before, table_id, column, value):
            said = grouped.setdefault((kind, target, table_id, column), [])
            if value not in said:
                said.append(value)
    found = []
    for (kind, target, table_id, column), gone in grouped.items():
        table = _resolved(snapshot, table_id)
        assert table is not None
        found.append(_values_card(snapshot, kind, target, table, column, gone))
    return found


def held_edits(
    snapshot: KnowledgeSnapshot,
    before: KnowledgeSnapshot | None,
    source_id: str | None = None,
) -> list[HeldEdit]:
    """Both kinds (module doc), of the tables of `source_id` (all: None)."""
    return [*basis_held(snapshot, before, source_id), *values_held(snapshot, before, source_id)]


def may_hold(snapshot: KnowledgeSnapshot, source_id: str | None = None) -> bool:
    """Whether `snapshot` may hold an edit of the tables of `source_id` (all: None) that
    held_edits finds: a decision not applied, or a value an edit names the data now does
    not hold. Only then is the knowledge before worth reading (a whole snapshot)."""
    if any(_held_basis(snapshot, i, source_id) is not None for i in range(len(snapshot.edits))):
        return True
    return any(
        _absent(snapshot, table_id, column, value)
        for _, _, table_id, column, value in _of_source(snapshot, source_id)
    )


def rebuilt(snapshot: KnowledgeSnapshot, held: HeldEdit) -> Change:
    """The change of `held` made again from the knowledge it is adopted on: refused (said
    in Korean) where the item changed since it was found, or its finding no longer holds."""
    if held.item and item_print(snapshot, held) != held.item:
        raise EditError(
            "이 카드를 만든 뒤 대상 항목이 바뀌었습니다. 다시 분석해 카드를 새로 받거나, "
            "지식 편집에서 직접 고치세요."
        )
    if held.code != "values.gone":
        index = next((i for i, raw in enumerate(snapshot.edits) if raw == held.edit), None)
        found = _held_basis(snapshot, index, None) if index is not None else None
        if found is None:
            raise EditError("이 결정은 이미 지금 원천에 적용되었거나 다시 결정되었습니다.")
        return _again(held.edit, found[2])
    if not held.empties and not still_held(snapshot, held):
        raise EditError("사라졌던 값이 다시 있거나 이 항목이 더 이상 그 값을 가리키지 않습니다.")
    change, _ = _without(
        snapshot,
        str(held.edit.get("kind")),
        held.target,
        _table_id(snapshot, held.table),
        held.column,
        set(held.values),
    )
    return change


class HeldCards:
    """Whether cards are still shown on one knowledge version (still_held), reading what
    its edits name once for every card."""

    def __init__(self, snapshot: KnowledgeSnapshot) -> None:
        self.snapshot = snapshot
        self._named: set[tuple[str, str, str, str, str]] | None = None
        self._edits: dict[str, int] | None = None

    def _index(self, raw: dict[str, Any]) -> int | None:
        if self._edits is None:
            # Made whole, then kept: readers in threads see none, or all of it.
            edits: dict[str, int] = {}
            for i, edit in enumerate(self.snapshot.edits):
                edits.setdefault(fingerprint(edit), i)
            self._edits = edits
        return self._edits.get(fingerprint(raw))

    def still_held(self, held: HeldEdit) -> bool:
        snapshot = self.snapshot
        if held.code != "values.gone":
            index = self._index(held.edit)
            found = _held_basis(snapshot, index, None) if index is not None else None
            return found is not None and held.key == fingerprint(
                ["held-edit", held.code, held.edit, found[2]]
            )
        if self._named is None:
            self._named = {
                (k, t, _table_id(snapshot, tb), c, v) for k, t, tb, c, v in _named(snapshot)
            }
        table = _table_id(snapshot, held.table)
        return any(
            (held.edit.get("kind"), held.target, table, held.column, v) in self._named
            and _absent(snapshot, table, held.column, v)
            for v in held.values
        )


def still_held(snapshot: KnowledgeSnapshot, held: HeldEdit) -> bool:
    """Whether the knowledge still shows what `held` found: the decision still not applied
    on the column's evidence now, or the item still naming values the data does not
    hold."""
    return HeldCards(snapshot).still_held(held)
