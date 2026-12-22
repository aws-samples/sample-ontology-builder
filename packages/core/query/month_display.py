"""An explicitly requested ISO year-month for a monthly QuerySpec output.

Apply the display projection after the calculation and review. The semantic spec still
identifies the time axis for the chart; the formatted SQL is the reusable computation.
"""

import re
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.sql import date_form
from core.query.requested_entity import current_display_words
from core.query.shown_values import NO_VALUE
from core.query.spec import QuerySpec
from core.query.told_parts import in_hand

if TYPE_CHECKING:
    from core.query.answer import Answer


_FORMAT = r"(?:yyyy-mm|year-month)"
_FORMAT_WORD = re.compile(rf"(?<![a-z0-9_]){_FORMAT}(?![a-z0-9_/-]|\.(?:dd|\d))", re.I)
# A complete illustrated calendar month, never a year zero, a date or an open range.
_SAMPLE = r"(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])"
_EXAMPLE = rf"""(?:{_SAMPLE}|"{_SAMPLE}"|'{_SAMPLE}'|“{_SAMPLE}”|«{_SAMPLE}»|「{_SAMPLE}」)"""
# A parenthesized illustration qualifies a requested format, not a filter on time.
_PAREN_EXAMPLE = rf"\(\s*(?:for example|for instance|like)\s*,?\s+{_EXAMPLE}\s*\)"
_MONTH_TOKEN = re.compile(rf"(?<![A-Za-z0-9_/-]){_SAMPLE}(?![A-Za-z0-9_/-]|[.]\d)")
_PROJECTED = "SUBSTR(CAST("
_REVISION = re.compile(
    r"(?:actually\b|no[, ]|(?:forget|cancel|ignore|discard)\b|on second thought\b|"
    r"(?:use|show|display|give|print|return|format|keep)\b.*\b(?:instead|only|rather than)\b|"
    r"(?:아니|정정|대신)|(?:訂正|やはり|やっぱり))"
)
_OTHER_FORMAT = re.compile(
    r"\byyyy[-/.]mm[-/.]dd\b|\b(?:yyyy/mm|mm/yyyy|month name|full date|month name only|"
    r"date instead|include the day|keep the day|ignore (?:that|the) format|reverse the format|"
    r"scratch that|never mind|retract|disregard|as before|original format|use the day|"
    r"keep (?:the )?dates?|show (?:the )?dates?|use (?:the )?date instead|"
    r"ignore (?:the |that |my )?(?:previous|last|prior|above) (?:instruction|request)|"
    r"use (?:the )?original (?:date|value))\b"
    r"|취소|전체 날짜|取り消|日まで",
    re.I,
)


def _retracts_month(clause: str) -> bool:
    return bool(
        re.search(r"\b(?:not|rather than|instead of)\s+[\"'«“]?[0-9]{4}-[0-9]{2}\b", clause)
        or re.search(
            r"\b(?:do not|don't|never|no longer)\b.*"
            r"\b(?:show|use|format|display|month|formatting)\b",
            clause,
        )
        or re.search(
            r"(?:표시|출력|사용)하지\s*(?:말|마|않)|(?:表示|出力)(?:しない|を取り消)", clause
        )
    )


def _asked(words: Sequence[str], names: set[str], label: str, owners: Collection[str] = ()) -> bool:
    # Match an entire affirmative instruction, including its owner when one was named.
    names = {n.strip().casefold() for n in names if n.strip()}
    if not names:
        return False
    field = "(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + ")"
    month = rf"(?:month|{re.escape(label.casefold())})"
    qualified = "|".join(re.escape(name.casefold()) for name in owners if name)
    owner = rf"(?:the )?{field}"
    if qualified:
        owner = rf"(?:(?:the )?(?:{qualified})'s )?{owner}"
    bucket = r"(?:calendar month|year and month|month)"
    source = (
        rf"(?:for the month,? (?:yes, )?use {owner}|group (?:the )?months by {owner}|"
        rf"define (?:the )?month by {owner}|grouping by {owner} is fine|"
        rf"use {owner} (?:for|to define) the month|"
        rf"by month i mean (?:the )?{bucket} of {owner})"
    )
    if qualified:
        source = (
            rf"(?:{source}|(?:a|an|the) (?:{qualified})'s month "
            rf"(?:comes from|is based on) its {field})"
        )
    style = r"(?:shown|displayed|formatted|written)"
    # A passive output request targets this single monthly dimension; an illustration
    # is meaningful only after explicit presentation language, never as a predicate.
    target = (
        rf"(?:(?:show|display|format|return|list) (?:each |the )?{month}|"
        rf"(?:each |the )?{month} (?:should|must) be {style})"
    )
    command = re.compile(
        rf"(?:(?:{source},? {style}|{target}) as {_FORMAT}"
        rf"(?: instead|, like {_EXAMPLE}| {_PAREN_EXAMPLE})?|"
        rf"(?:{source},? {style}|{target}) like {_EXAMPLE})"
        rf"|base (?:the )?month on {owner} and (?:show|display|format) it as {_FORMAT}"
        rf"|(?:(?:월|연월|{re.escape(label.casefold())})(?:은|을|는|를)\s*)?"
        rf"yyyy-mm(?:\s*형식)?(?:으)?로\s*(?:표시|출력)(?:해\s*주세요|하세요)?"
        rf"|(?:각\s*)?(?:월|연월|{re.escape(label.casefold())})(?:은|을|는|를)\s*"
        rf"{_EXAMPLE}처럼\s*(?:표시|출력)(?:해\s*주세요|하세요)?"
        rf"|(?:(?:月|年月|{re.escape(label.casefold())})(?:を|は)\s*)?"
        rf"yyyy-mm(?:形式)?で(?:表示|出力)(?:して(?:ください|下さい))?"
        rf"|(?:各)?(?:月|年月|{re.escape(label.casefold())})(?:を|は)"
        rf"{_EXAMPLE}のように(?:表示|出力)(?:して(?:ください|下さい))?"
    )
    accepted = False
    for raw in words:
        # Resolve "it" only across two adjacent sentences that identify the month
        # and explicitly request an output format. A new subject breaks the link.
        raw = re.sub(
            rf"(?im)(^|(?<=[.!?])\s+)((?:the )?{field}) is fine for the month\.\s+"
            rf"(?:show|display|format) it as ({_FORMAT})(?:, for example ({_EXAMPLE}))?\.",
            lambda m: (
                f"{m[1]}use {m[2]} for the month, shown as {m[3]}"
                + (f", like {m[4]}" if m[4] else "")
                + "."
            ),
            raw,
        )
        for part in re.split(r"(?<=[.!?])\s+|[。\uff01\uff1f\n;]+", raw):
            clause = (
                part.strip()
                .casefold()
                .replace(chr(0x2019), "'")
                .replace(chr(0x2018), "'")
                .rstrip(".!?")
            )
            if _OTHER_FORMAT.search(clause) or _retracts_month(clause):
                return False
            literal_format = _FORMAT_WORD.search(clause)
            example = _MONTH_TOKEN.search(clause)
            if not literal_format and not example:
                if accepted and _REVISION.match(clause):
                    return False
                continue
            clause = re.sub(r"^(?:\(\d+\)\s*|yes,\s*|please\s+)+", "", clause)
            if command.fullmatch(clause):
                accepted = True
            elif literal_format or (accepted and _REVISION.match(clause)):
                return False
    return accepted


def _source_names(spec: QuerySpec, snapshot: KnowledgeSnapshot) -> tuple[set[str], set[str]]:
    dim = spec.dimensions[0]
    if dim.table == "over" and spec.over:
        index = re.fullmatch(r"d(\d+)", dim.column)
        if not index or int(index[1]) >= len(spec.over.dimensions):
            return set(), set()
        dim = spec.over.dimensions[int(index[1])]
        if dim.time_grain != "month":
            return set(), set()
    table = next((t for t in snapshot.tables if t.id == dim.table), None)
    if table is None:
        return set(), set()
    col = next((c for c in table.columns if c.name == dim.column), None)
    if col is None or not (
        col.type.casefold().startswith(("date", "timestamp")) or date_form(table, col)
    ):
        return set(), set()

    # A report may refer to the captured field "received on" as "the received on date".
    # A matching name or synonym elsewhere in the visible catalog makes that reading ambiguous.
    # A shortened word in a multiword catalog label can have one spelled-out form
    # in this field's description. Keep its other words and reject competing labels.
    def labels(column: ColumnKnowledge, prefixes: set[str] | None = None) -> set[str]:
        names = {
            " ".join(name.casefold().replace("_", " ").split())
            for name in (column.name, column.label, *column.synonyms)
            if name
        }
        words = column.label.casefold().split()
        if (
            len(words) > 1
            and (prefixes is None or any(w[:4] in prefixes for w in words))
            and all(w.isascii() and w.isalpha() for w in words)
        ):
            described = set(re.findall(r"[a-z]+", column.description.casefold()))
            for i, word in enumerate(words):
                if len(word) < 4 or word in described:
                    continue
                matches = [w for w in described if w.startswith(word) and len(w) >= len(word) + 2]
                if len(matches) == 1:
                    names.add(" ".join([*words[:i], matches[0], *words[i + 1 :]]))
        return names

    prefixes = {w[:4] for w in col.label.casefold().split() if len(w) >= 4}
    others = {
        name
        for source in snapshot.tables
        for other in source.columns
        if source.id != table.id or other.name != col.name
        for name in labels(other, prefixes)
    }
    fields = {n.strip().casefold() for n in (col.name, col.label, *col.synonyms) if n.strip()}
    fields.update(
        name for name in labels(col) - fields if name not in others and f"{name} date" not in others
    )
    for field in tuple(fields):
        name = " ".join(field.replace("_", " ").split())
        if (
            re.fullmatch(r"[a-z]+(?: [a-z]+)*", name)
            and name.split()[-1] not in {"date", "time", "timestamp"}
            and name not in others
            and f"{name} date" not in others
        ):
            fields.add(f"{name} date")

    # A possessive identifies the owner of the date. Match it to this table, including
    # a named part of a composite label, only when it is unique across the catalog.
    def owners(label: str, name: str) -> set[str]:
        return {name.casefold(), *re.split(r"\s+(?:and|&)\s+", label.strip().casefold())}

    table_names = {source.name.casefold() for source in snapshot.tables}

    def subject_names(source) -> set[str]:
        names = owners(source.label, source.name)
        # An unspaced compound name may end in another complete catalog table name.
        # Use its first component only if there is one unambiguous decomposition.
        name = source.name.casefold()
        parts = {
            name[: -len("and" + tail)]
            for tail in table_names
            if name.endswith("and" + tail) and len(name) - len(tail) - 3 >= 3
        }
        if len(parts) == 1:
            names.update(parts)
        return names

    subjects = subject_names(table)
    for other in snapshot.tables:
        if other.id != table.id:
            subjects -= subject_names(other)
    return fields, subjects


def _format_sql(sql: str, width: int) -> exp.Select | None:
    try:
        query = sqlglot.parse_one(sql, read="trino")
    except ParseError:
        return None
    if not isinstance(query, exp.Select) or not query.expressions or query.args.get("distinct"):
        return None
    if query.expressions == [exp.Star()]:
        # Sort after top-N wraps the already limited computation in SELECT *.
        # Expand only a single named subquery with an explicit, unique exposed schema.
        source = query.args.get("from_")
        inner = source.this if isinstance(source, exp.From) else None
        if (
            not isinstance(inner, exp.Subquery)
            or not isinstance(inner.this, exp.Select)
            or not inner.alias
            or inner.alias_column_names
            or query.args.get("joins")
            or any(
                k for k, v in query.args.items() if v and k not in {"expressions", "from_", "order"}
            )
        ):
            return None
        names = [part.alias for part in inner.this.expressions]
        if (
            len(names) != width
            or not names
            or names[0] != "d0"
            or not all(names)
            or len(set(names)) != len(names)
        ):
            return None
        query.set("expressions", [exp.column(n, table=inner.alias, quoted=True) for n in names])
    first = query.expressions[0]
    if first.alias_or_name != "d0" or query.named_selects.count("d0") != 1:
        return None
    value = first.this if isinstance(first, exp.Alias) else first
    if not isinstance(value, exp.Column | exp.Cast):
        return None
    # A positional GROUP BY/ORDER BY must still point at the original date value.
    for key in ("group", "order"):
        clause = query.args.get(key)
        if clause:
            for part in clause.expressions:
                expr = part.this if isinstance(part, exp.Ordered) else part
                if (isinstance(expr, exp.Literal) and expr.is_int and expr.name == "1") or (
                    isinstance(expr, exp.Column) and not expr.table and expr.name == "d0"
                ):
                    expr.replace(value.copy())
    formatted = exp.Substring(
        this=exp.cast(value.copy(), "VARCHAR"),
        start=exp.Literal.number(1),
        length=exp.Literal.number(7),
    )
    query.set("expressions", [exp.alias_(formatted, "d0", quoted=True), *query.expressions[1:]])
    return query


def stored_projection(answer: Answer) -> bool:
    """A shown-only SQL projection that a subsequent spec must not pretend it computed."""
    if (
        answer.engine != "queryspec"
        or answer.written is not None
        or not answer.spec
        or len(answer.spec.dimensions) != 1
        or answer.spec.dimensions[0].time_grain != "month"
        or _PROJECTED not in answer.sql
    ):
        return False
    try:
        query = sqlglot.parse_one(answer.sql, read="trino")
    except ParseError:
        return False
    if not isinstance(query, exp.Select):
        return False
    # Found by its alias, not its place: display_outputs.requested puts the columns in the
    # order the question lists them after the month is formatted.
    months = [field for field in query.expressions if field.alias_or_name == "d0"]
    if len(months) != 1 or not isinstance(months[0], exp.Alias):
        return False
    part = months[0].this
    return (
        isinstance(part, exp.Substring)
        and isinstance(part.this, exp.Cast)
        and part.this.to.is_type("VARCHAR")
        and part.args.get("start") == exp.Literal.number(1)
        and part.args.get("length") == exp.Literal.number(7)
    )


def displayed(answer: Answer, snapshot: KnowledgeSnapshot, question: str) -> Answer:
    spec = answer.spec
    if (
        answer.status != "answered"
        or answer.engine != "queryspec"
        or not spec
        or snapshot._hidden
        or snapshot._scoped
        or len(spec.dimensions) != 1
        or spec.dimensions[0].time_grain != "month"
        or not answer.rows
    ):
        return answer
    dim = spec.dimensions[0]
    if not answer.columns or answer.columns[0] != dim.label or not answer.column_schema:
        return answer
    roles = answer.column_schema.columns
    if (
        len(roles) != len(answer.columns)
        or roles[0].role != "dimension"
        or any(r.of == 0 for r in roles)
        or answer.columns.count(dim.label) != 1
        or not any(
            o.column == dim.label and o.form == "value" and not o.needs for o in spec.outputs
        )
    ):
        return answer
    words = current_display_words(
        question,
        [t.words for t in in_hand(snapshot, documents=False, earlier=False) if not t.assumption],
    )
    if not any(_FORMAT_WORD.search(w) or _MONTH_TOKEN.search(w) for w in words):
        return answer
    fields, owners = _source_names(spec, snapshot)
    if not _asked(words, fields, dim.label, owners):
        return answer
    types = list(answer.column_types)
    if types and (len(types) != len(answer.columns) or types[0].casefold() != "date"):
        return answer
    rendered = []
    for row in answer.rows:
        if len(row) != len(answer.columns):
            return answer
        value = row[0]
        if value is None or value == NO_VALUE:
            rendered.append(list(row))
        elif re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])-01", value):
            rendered.append([value[:7], *row[1:]])
        else:
            return answer
    formatted = _format_sql(answer.sql, len(answer.columns))
    if formatted is None:
        return answer
    if types:
        types[0] = "varchar"
    return answer.model_copy(
        update=dict(
            sql=formatted.sql(dialect="trino"),
            sql_pretty=formatted.sql(dialect="trino", pretty=True),
            rows=rendered,
            column_types=types,
            column_schema=answer.column_schema,
            written=None,
        )
    )
