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
  basis and is replayed whatever the column now holds. A value the column listed before the
  analysis (every value of it known, assemble._observed_values) and lists no more, or a
  column gone from a table still read, is said; `change` is the edit without those values:
  adopted, they are dropped; rejected, the edit stays as it is.

Each is keyed by what it is about and what it found (`key`), so the same finding of two
analyses is one; `still_held` says whether the knowledge now still shows it.
"""

from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.edit import (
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
    # The change a person adopts (Change, as dumped): the edit applied again, or the item
    # without the values gone.
    change: dict[str, Any]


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
    edits = snapshot.edits
    for index, raw in enumerate(edits):
        recorded = _recorded_basis(raw)
        if raw.get("kind") != "column.update" or not recorded:
            continue
        table = _resolved(snapshot, str(raw.get("table", "")))
        column = _column(table, str(raw.get("column", "")))
        if table is None or column is None or (source_id and table.source_id != source_id):
            continue
        now = no_value_basis(table, column)
        if recorded == now:
            continue
        values = _decided_values(raw)
        # Decided again since, on the evidence now: nothing is held.
        if any(
            later.get("kind") == "column.update"
            and _resolved(snapshot, str(later.get("table", ""))) is table
            and later.get("column") == column.name
            and _recorded_basis(later) == now
            and values <= _decided_values(later)
            for later in edits[index + 1 :]
        ):
            continue
        again = dict(raw)
        if raw.get("no_value_basis"):
            again["no_value_basis"] = now
        if raw.get("value_decision"):
            again["value_decision"] = {**raw["value_decision"], "basis": now}
        change = ColumnUpdate.model_validate(again)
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
            values=sorted(values),
            question=f"{shown}: 원천이 바뀌어 적용하지 않은 결정을 다시 적용할까요?",
            reason=reason,
            alternatives=[f"{AGAIN} (채택)", f"{DROP} (거절)"],
            change=change.model_dump(mode="json"),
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
            if f.op not in {"=", "!=", "in", "not in"}:
                continue
            values = f.value if isinstance(f.value, list) else [f.value]
            found += [("metric", metric.id, metric.table, f.column, str(v)) for v in values]
    return found


def _gone(
    snapshot: KnowledgeSnapshot,
    before: KnowledgeSnapshot | None,
    table_id: str,
    column: str,
    value: str,
) -> bool:
    """Whether the column no longer holds `value` that it held: listed before (every value
    known) and not now, or the column gone from a table still read. With no `before`, a
    value not listed now, of a column whose values are all listed."""
    table = _resolved(snapshot, table_id)
    if table is None:
        return False  # a table not read this time: nothing is known of it now
    now = _column(table, column)
    then = _column(_resolved(before, table_id), column) if before is not None else None
    if now is None:
        return before is None or then is not None
    if not now.values or value in now.values:
        return False
    return before is None or (then is not None and value in then.values)


def _without(
    snapshot: KnowledgeSnapshot, kind: str, target: str, table: str, column: str, gone: set[str]
):
    """The change dropping `gone` of the column from the item (module doc)."""
    if kind == "term":
        term = next(t for t in snapshot.terms if t.term == target)
        refers = []
        for ref in term.refers:
            if _table_id(snapshot, ref.table or "") == table and ref.column == column:
                kept = [v for v in ref.values if v not in gone]
                if not kept:
                    continue  # a refer of no value left would mean the whole column
                ref = ref.model_copy(update={"values": kept})
            refers.append(ref)
        return TermUpdate(term=term.term, refers=refers)
    if kind == "code_label":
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
        return TermAdd(term=term.model_copy(update={"document_definition": definition}))
    metric = next(m for m in snapshot.metrics if m.id == target)
    filters = []
    for f in metric.filters:
        if f.column == column and f.op in {"=", "!=", "in", "not in"}:
            values = f.value if isinstance(f.value, list) else [f.value]
            kept = [v for v in values if str(v) not in gone]
            if not kept:
                continue
            f = f.model_copy(update={"value": kept if isinstance(f.value, list) else kept[0]})
        filters.append(f)
    return MetricUpdate(metric=metric.id, filters=filters)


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
    for kind, target, table_id, column, value in _named(snapshot):
        table = _resolved(snapshot, table_id)
        if table is None or (source_id and table.source_id != source_id):
            continue
        if _gone(snapshot, before, table.id, column, value):
            said = grouped.setdefault((kind, target, table.id, column), [])
            if value not in said:
                said.append(value)
    found = []
    for (kind, target, table_id, column), gone in grouped.items():
        table = _resolved(snapshot, table_id)
        assert table is not None
        shown = _shown(table, column)
        listed = ", ".join(f"'{v}'" for v in gone)
        whole = _column(table, column) is None
        metric = next((m.label or m.name for m in snapshot.metrics if m.id == target), target)
        what = {
            "term": f"용어 '{target}'이(가) 가리키는",
            "code_label": f"용어 '{target}'의 문서 정의가 이름을 붙인",
            "metric": f"지표 '{metric}'의 필터",
        }[kind]
        said = (
            f"{shown} 컬럼이 새로 분석한 데이터에 없습니다"
            if whole
            else f"{shown}의 값 {listed}이(가) 이전 분석에는 있었고 새로 분석한 데이터에는 없습니다"
        )
        change = _without(snapshot, kind, target, table.id, column, set(gone))
        found.append(
            HeldEdit(
                key=fingerprint(
                    ["held-edit", "values.gone", kind, target, table.id, column, sorted(gone)]
                ),
                code="values.gone",
                edit={"kind": kind, "target": target},
                target=target,
                table=table.id,
                column=column,
                values=gone,
                question=f"{what} 값 {listed}이(가) 원천에서 사라졌습니다. 그 값을 뺄까요?",
                reason=(
                    f"{said}. 사람이 정한 이 수정은 다시 분석할 때 그대로 적용되어, 지금은 없는 "
                    f"값을 가리킵니다. 이 후보를 거절하면 그대로 다시 적용한 채로 두고({AGAIN}), "
                    f"채택하면 사라진 값을 뺍니다({DROP})."
                ),
                alternatives=[f"{AGAIN} (거절)", f"{DROP}: 사라진 값을 뺌 (채택)"],
                change=change.model_dump(mode="json"),
            )
        )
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
    held_edits finds: what says the knowledge before is worth reading (a whole snapshot)."""
    if basis_held(snapshot, None, source_id):
        return True
    return any(
        (table := _resolved(snapshot, table_id)) is not None
        and (not source_id or table.source_id == source_id)
        for _, _, table_id, _, _ in _named(snapshot)
    )


def still_held(snapshot: KnowledgeSnapshot, held: HeldEdit) -> bool:
    """Whether the knowledge still shows what `held` found: the decision still not applied
    on the column's evidence now, or the item still naming values its column does not
    hold."""
    if held.code != "values.gone":
        return held.key in {h.key for h in basis_held(snapshot)}
    named = {(k, t, _table_id(snapshot, tb), c, v) for k, t, tb, c, v in _named(snapshot)}
    table = _table_id(snapshot, held.table)
    return any(
        (held.edit.get("kind"), held.target, table, held.column, v) in named
        and _gone(snapshot, None, table, held.column, v)
        for v in held.values
    )
