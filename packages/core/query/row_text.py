"""Two text dimensions of the same visible row, shown in the exact format a reply supplies."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp

from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.query.column_schema import ColumnRole, ColumnSchema, project_schema
from core.query.spec import QuerySpec
from core.query.told_parts import in_hand

if TYPE_CHECKING:
    from core.query.answer import Answer


@dataclass(frozen=True)
class Projection:
    label: str
    first: str
    second: str
    separator: str
    outputs: tuple[int, ...]


def _confirmed_format(reply: str, needs: str) -> tuple[str, str, str, str, str] | None:
    """A current answer naming both fields, their order and their literal separator."""
    match = re.fullmatch(
        r"""(?:it's|it is) the ([\w -]+?) and the ([\w -]+?) joined together as """
        r'"([\w]+)( (?:->|→|/|\|) )([\w]+)"\.'
        r'(?: for example, "[\w -]+?\4[\w -]+?"\.)?'
        r'(?:(?: it is| it\'s) just those two values with "\4" in between\.)?',
        reply.strip().casefold(),
    )
    if not match:
        return None
    left, right, short_left, separator, short_right = match.groups()
    if (
        short_left not in left.split()
        or short_right not in right.split()
        or short_left == short_right
    ):
        return None
    if needs:
        # Resolve only the stated formatting limitation. A missing definition or
        # another unresolved calculation still belongs to the ordinary answer path.
        literal = re.escape(short_left + separator + short_right)
        if not re.fullmatch(
            rf"the [\w ]+ must be written as one '{literal}' string, which this spec cannot build; "
            r"[\w ]+ are shown as separate columns\.",
            needs.casefold(),
        ):
            return None
    return left, right, separator, short_left, short_right


def _asked_pair(spec: QuerySpec, snapshot: KnowledgeSnapshot, question: str) -> Projection | None:
    told = in_hand(snapshot, documents=False, earlier=False)
    replies = [r.words for r in told]
    if not replies or not spec.outputs or snapshot._hidden or snapshot._scoped:
        return None
    # These fields are actually selected, as plain text dimensions of the same row.
    sources = {t.id: t for t in snapshot.tables}
    fields = []
    for d in spec.dimensions:
        table = sources.get(d.table)
        if not table or d.model_dump(
            exclude_defaults=True, exclude={"table", "column", "label", "via"}
        ):
            continue
        col = next((c for c in table.columns if c.name == d.column), None)
        if (
            col
            and col.role in {"dimension", "attribute"}
            and col.type.casefold() in {"string", "varchar", "text"}
        ):
            fields.append((d, {s.casefold() for s in (col.name, col.label, *col.synonyms) if s}))
    if len(fields) < 2:
        return None
    matches = []
    for n, output in enumerate(spec.outputs):
        if output.form != "value" or not output.asked:
            continue
        label = output.asked.split(" (", 1)[0].strip()
        if len(label) > 75 or not re.fullmatch(r"[\w -]+", label):
            continue
        request_sentences = re.split(r"[.!?;\n]", question.casefold())
        mentioned = [x for x in request_sentences if label.casefold() in x]
        if len(mentioned) != 1 or not re.search(
            r"\b(?:show|list|display|include|need|want)\b", mentioned[0]
        ):
            continue
        if re.search(
            r"\b(?:words?|example|document|manual|draft|instead of (?:showing )?"
            + re.escape(label.casefold())
            + r"|do not|omit|exclude)\b",
            mentioned[0],
        ):
            continue
        duplicates = tuple(i for i, o in enumerate(spec.outputs) if o.asked == output.asked)
        if (
            n != duplicates[0]
            or len(duplicates) > 2
            or any(spec.outputs[i].needs != output.needs for i in duplicates)
        ):
            continue
        # A complete affirmative direction for this output, quoted by the current speaker.
        confirmed = (
            _confirmed_format(replies[-1], output.needs)
            if told[-1].term.casefold() == label.casefold()
            and not told[-1].assumption
            and not told[-1].offered
            else None
        )
        if output.needs and not confirmed:
            continue
        name = re.escape(label.casefold())
        starts = (
            rf"(?:by {name},? i mean |{name} (?:should be |means )"
            rf"|your reading of {name} is right: )"
        )
        statements = [
            c.strip() for r in replies for c in re.split(r"(?<=[.!?])\s+|[\n;]+", r.casefold())
        ]
        named_pair = (
            rf"(?:the )?{name} is (?:the )?([\w -]+?) and (?:the )?([\w -]+?) "
            r'(?:written|joined(?: together)?) as ["“]([^"”]+)["”]\.?'
        )
        ordered_pair = (
            rf'show (?:the )?{name} as one value: ([\w -]+?), then "( (?:->|→|/|\|) )", '
            r"then ([\w -]+?)\."
        )
        clauses = [
            s
            for s in statements
            if re.match(starts, s) or re.fullmatch(named_pair, s) or re.fullmatch(ordered_pair, s)
        ]
        if confirmed:
            # The last reply answers a clarification specifically about this output.
            clauses = [replies[-1].casefold()]
        if len(clauses) != 1:
            continue
        statement = clauses[0]
        if re.search(
            r"\b(?:not|never|instead|except|maybe|separately|separate columns"
            r"|also show|own columns)\b",
            statement,
        ):
            continue
        # Only this one unqualified output instruction can supply the binding.
        # A later reversal, an alternative, or another language that this grammar
        # cannot disambiguate is not an affirmative declaration about both fields.
        if any(re.search(r"[가-힣ぁ-ヿ一-龯]", text) for text in [question, *replies]):
            continue
        other_clauses = [text for text in statements if text != statement]
        if any(
            re.search(
                r"[가-힣ぁ-ヿ一-龯]|\b(?:instead|reverse|reversed|opposite|swap|earlier path|"
                r"not the earlier|rather than|separately|ignore|except|different format|retract"
                r"|other direction|other order|do not show|do not use|previous example|manual|"
                r"saved copy|next month|another team|previous version|last year|draft|retired"
                r"|in the future|future report|different report|different team|original columns)\b",
                text,
            )
            for text in other_clauses
        ):
            continue
        clause = statement.split(", for example", 1)[0]
        if any(t in statement for t in (" as an example", " a draft", " for next", " for another")):
            continue
        declared = re.fullmatch(named_pair, clause)
        ordered = re.fullmatch(ordered_pair, clause)
        if ordered:
            # The example supplies the physical field names independently of the output labels.
            following = statements[statements.index(statement) + 1 :]
            example = re.fullmatch(r'for example, "([^"]+)"\.', following[0]) if following else None
            if not example or any(
                label.casefold() in s
                or re.search(
                    r"\b(?:actually|never mind|scratch that|cancel|disregard|forget that|"
                    r"keep them apart|two columns|change the separator)\b",
                    s,
                )
                for s in following[1:]
            ):
                continue
            examples = [example[1]]
        elif confirmed:
            left_name, right_name, separator, short_left, short_right = confirmed
            examples = [left_name + separator + right_name]
        elif declared:
            # Later replies may replace the format. Only a final declaration binds it.
            later_statements = statements[statements.index(statement) + 1 :]
            separator = re.search(r" (?:->|→|/|\|) ", declared[3])
            example_only = (
                len(later_statements) == 1
                and separator is not None
                and re.fullmatch(
                    rf'for example, "[\w -]+{re.escape(separator[0])}[\w -]+"\.',
                    later_statements[0],
                )
            )
            if later_statements and not example_only:
                continue
            examples = [declared[3]]
        elif clause.startswith("your reading of "):
            examples = [clause.partition(":")[2].strip().removesuffix(".")]
        else:
            # The literal format must consist only of the two named fields. Its
            # declaration can repeat the explicit separator in an example of the pair.
            tail = re.search(
                r'(?:shown as |written like |written as |for example )["“]([^"”]+)["”]\)?[.]?$',
                clause,
            )
            examples = [tail[1]] if tail else []
        if not examples:
            continue
        # Only a spelled-out pair, with catalog names on either side. The equals and
        # ordering signs in arithmetic or conditions do not declare an output format.
        parsed = []
        for a, an in fields:
            for b, bn in fields:
                if a is b or a.table != b.table or a.via != b.via or a.column == b.column:
                    continue
                if declared and (
                    declared[1] not in an | {a.label.casefold()}
                    or declared[2] not in bn | {b.label.casefold()}
                ):
                    continue
                if ordered and (
                    ordered[1] != a.label.casefold()
                    or ordered[3] != b.label.casefold()
                    or examples[0] != a.column.casefold() + ordered[2] + b.column.casefold()
                ):
                    continue
                left_names, right_names = an, bn
                if confirmed and (left_name not in an or right_name not in bn):
                    # The earlier declaration must bind the same labels to the physical
                    # source fields. Matching a writer's proposed labels alone is unsafe.
                    if not (
                        (a.label.casefold(), b.label.casefold()) == (left_name, right_name)
                        or (a.column.casefold(), b.column.casefold()) == (short_left, short_right)
                    ):
                        continue
                    source_pair = a.column.casefold() + separator + b.column.casefold()
                    if not any(
                        (earlier := re.fullmatch(named_pair, s))
                        and earlier.groups() == (left_name, right_name, source_pair)
                        for s in statements
                    ):
                        continue
                    left_names, right_names = {left_name}, {right_name}
                for left in left_names:
                    for right in right_names:
                        pair = (
                            rf"(?<!\w){re.escape(left)}( (?:->|→|/|\|) )"
                            rf"{re.escape(right)}(?!\w)"
                        )
                        if m := re.fullmatch(pair, examples[0]):
                            parsed.append((a.label, b.label, m[1]))
        if len(set(parsed)) != 1:
            continue
        left, right, separator = parsed[0]
        if left == right or any(
            v.column and v.column not in (left, right)
            for v in (spec.outputs[i] for i in duplicates)
        ):
            continue
        if any(
            o.column in (left, right) for i, o in enumerate(spec.outputs) if i not in duplicates
        ):
            continue
        # The same label or either operand as a separately requested field makes
        # the transformation ambiguous, even if the writer omitted that assertion.
        others = " ".join([question, *(s for s in statements if s != statement)]).casefold()
        if re.search(
            r"\b(?:separately|separate columns|individual columns|each column|own columns"
            r"|rather than|instead of joining)\b",
            others,
        ):
            continue
        operand_words = {
            s for d, names in fields if d.label in {left, right} for s in names if len(s) > 3
        }
        if any(
            re.search(
                rf"\b(?:also (?:show|include)|show (?:the )?|include the )\s*{re.escape(s)}\b",
                others,
            )
            for s in operand_words
        ):
            continue
        matches.append(Projection(label, left, right, separator, duplicates))
    return matches[0] if len(matches) == 1 else None


def _project_sql(
    sql: str,
    names: list[str],
    first: int,
    second: int,
    separator: str,
) -> str | None:
    """Change only the displayed projection; bind positional/same-level ordering first."""
    try:
        query = sqlglot.parse_one(sql, read="trino")
    except sqlglot.errors.SqlglotError:
        return None
    if not isinstance(query, exp.Select) or query.args.get("distinct"):
        return None
    if len(query.expressions) == 1 and isinstance(query.expressions[0], exp.Star):
        source = query.args.get("from_")
        if (
            not source
            or not isinstance(source.this, exp.Subquery)
            or query.args.get("joins")
            or not isinstance(source.this.this, exp.Select)
        ):
            return None
        if source.this.this.named_selects != names:
            return None
        query.set("expressions", [exp.column(n, quoted=True) for n in names])
    if query.named_selects != names or len(set(names)) != len(names):
        return None
    if "displayed_pair" in {n.casefold() for n in query.named_selects}:
        return None
    projections = [p.this if isinstance(p, exp.Alias) else p for p in query.expressions]
    for k in ("group", "order"):
        clause = query.args.get(k)
        for item in clause.expressions if clause else ():
            val = item.this if isinstance(item, exp.Ordered) else item
            if isinstance(val, exp.Literal) and val.is_int:
                idx = int(val.name) - 1
                if not 0 <= idx < len(projections):
                    return None
                val.replace(projections[idx].copy())
            elif isinstance(val, exp.Column):
                if not val.table and val.name in (names[first], names[second]):
                    return None
            else:
                return None
    if query.args.get("having") or query.args.get("qualify"):
        return None
    pieces = list(query.expressions)
    expr = exp.DPipe(
        this=exp.DPipe(this=projections[first].copy(), expression=exp.Literal.string(separator)),
        expression=projections[second].copy(),
    )
    slot, removed = sorted((first, second))
    pieces[slot] = exp.alias_(expr, "displayed_pair", quoted=True)
    query.set("expressions", [p for i, p in enumerate(pieces) if i != removed])
    return query.sql(dialect="trino")


def _replacing_outputs(question: str) -> bool:
    """A single new projection cannot prove that every field the asker asked to
    replace has disappeared. Leave that joint request to the existing answer path.
    Adding or formatting a field in a follow-up does not itself replace any field.
    """
    return bool(
        re.search(
            r"\binstead of (?:showing|displaying|listing) [^.!?;]+?,\s*"
            r"(?:please )?(?:show|display|list)\b",
            question,
            re.I,
        )
    )


def _internal_columns(
    question: str,
    spec: QuerySpec,
    pair: Projection,
    added_keys: tuple[str, ...],
    snapshot: KnowledgeSnapshot,
) -> set[str]:
    """Only narrow an exhaustive list the person asked to see, in its stated order."""
    from core.query.display_outputs import _separately_requested

    outputs = [o.asked.casefold() for o in spec.outputs]
    listed = re.search(r"(?:^|[.!?]\s+)list (?:each )?([^.!?]+)[.!?]?", question.casefold())
    if not listed:
        return set()
    items = [
        re.sub(r"^(?:the |each )", "", s.strip())
        for s in re.split(r",\s*(?:and\s+)?|\s+and\s+", listed[1])
    ]

    # "Each records ID" and "record ID" identify the same requested column.
    def item_name(item: str) -> str:
        return re.sub(r"\brecords(?:'|\u2019)? id\b", "record id", item)

    if list(map(item_name, items)) != list(map(item_name, outputs)) or len(set(outputs)) != len(
        outputs
    ):
        return set()
    requested = {o.column for o in spec.outputs if o.column} | {pair.first, pair.second}
    if any(not o.column and i not in pair.outputs for i, o in enumerate(spec.outputs)):
        return set()
    internal = set(added_keys) - requested
    ids = {o.column for o in spec.outputs if o.identifier}
    for i, m in enumerate(spec.measures):
        if (
            m.label not in requested
            and m.aggregation in {"min", "max"}
            and not m.model_dump(
                exclude_defaults=True, exclude={"label", "table", "column", "aggregation"}
            )
            and any(order and order.measure == i for order in (spec.sort, spec.top))
            and any(
                d.label in ids
                and (d.table, d.column) == (m.table, m.column)
                and not d.model_dump(exclude_defaults=True, exclude={"label", "table", "column"})
                for d in spec.dimensions
            )
        ):
            internal.add(m.label)
    words = (question, *(t.words for t in in_hand(snapshot, documents=False, earlier=False)))
    if any(
        re.search(r"\b(?:also|additionally|as well as|all (?:fields|keys|columns))\b", clause, re.I)
        for words_of_turn in words
        for clause in re.split(r"[.!?;\n]", words_of_turn)
        if not re.fullmatch(
            r"\s*i also only want the top \d+ (?:rows|records),? sorted by [\w -]+"
            r" from (?:lowest to highest|highest to lowest)\s*",
            clause,
            re.I,
        )
    ):
        return set()
    return {k for k in internal if not _separately_requested(k, words)}


def projected(
    answer: Answer,
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    raw: QueryResult,
    *,
    added_keys: tuple[str, ...] = (),
) -> tuple[Answer, QuerySpec]:
    pair = _asked_pair(spec, snapshot, answer.question)
    schema = answer.column_schema
    if not pair or not schema or not raw.rows or (answer.read and answer.read.ratios):
        return answer, spec
    cols = answer.columns
    if _replacing_outputs(answer.question):
        return answer, spec
    if (
        len({c.casefold() for c in cols}) != len(cols)
        or any(cols.count(n) != 1 for n in [pair.first, pair.second])
        or pair.label.casefold() in {c.casefold() for c in cols}
    ):
        return answer, spec
    a, b = cols.index(pair.first), cols.index(pair.second)
    if any(len(r) != len(raw.columns) for r in raw.rows) or len(raw.rows) != len(answer.rows):
        return answer, spec
    if (
        schema.columns[a].role != "dimension"
        or schema.columns[b].role != "dimension"
        or any(c.of in (a, b) for c in schema.columns)
    ):
        return answer, spec
    raw_a, raw_b = a, b
    if len(raw.columns) != len(cols):
        # Code dictionaries add display companions after execution. The SQL keeps its
        # normal raw schema; no dictionary entries are selected or copied into it.
        expected = [f"d{i}" for i in range(len(spec.dimensions))] + [
            f"m{i}" for i in range(len(spec.measures))
        ]
        raw_positions = [
            i for i, role in enumerate(schema.columns) if role.role != "dimension_label"
        ]
        if list(raw.columns) != expected or len(raw_positions) != len(expected):
            return answer, spec
        if a not in raw_positions or b not in raw_positions:
            return answer, spec
        raw_a, raw_b = raw_positions.index(a), raw_positions.index(b)
    hidden: set[int] = set()
    sql_source, names = answer.sql, list(raw.columns)
    if len(names) == len(cols):
        from core.query.display_outputs import _visible_sql

        internal = _internal_columns(answer.question, spec, pair, added_keys, snapshot)
        hidden = {i for i, name in enumerate(cols) if name in internal}
        if hidden and not any(c.of in hidden for c in schema.columns):
            retained = [i for i in range(len(cols)) if i not in hidden]
            reduced_sql = _visible_sql(sql_source, names, retained)
            if reduced_sql is not None:
                sql_source = reduced_sql.sql("trino")
                names = [names[i] for i in retained]
            else:
                hidden.clear()
        else:
            hidden.clear()
    projected_a = raw_a - sum(i < raw_a for i in hidden)
    projected_b = raw_b - sum(i < raw_b for i in hidden)
    sql = _project_sql(sql_source, names, projected_a, projected_b, pair.separator)
    if sql is None:
        return answer, spec
    slot, removed = sorted((a, b))
    keep = [i for i in range(len(cols)) if i != removed and i not in hidden]
    slot = keep.index(slot)
    reduced = project_schema(schema, keep)
    if reduced is None:
        return answer, spec
    roles = list(reduced.columns)
    roles[slot] = ColumnRole(role="unknown")
    columns = [cols[i] for i in keep]
    columns[slot] = pair.label
    rows = []
    for x, y in zip(raw.rows, answer.rows, strict=True):
        vals = [y[i] for i in keep]
        left, right = x[raw_a], x[raw_b]
        if (
            not isinstance(left, str)
            or not isinstance(right, str)
            or not left.strip()
            or not right.strip()
        ):
            return answer, spec
        vals[slot] = left + pair.separator + right
        rows.append(vals)
    types = [answer.column_types[i] for i in keep] if answer.column_types else []
    if types:
        types[slot] = "varchar"
    if answer.column_readings:
        return answer, spec
    outputs = [
        o.model_copy(update={"column": pair.label, "needs": ""}) if i == pair.outputs[0] else o
        for i, o in enumerate(spec.outputs)
        if i not in pair.outputs[1:]
    ]
    effective = spec.model_copy(update={"outputs": outputs})
    return answer.model_copy(
        update=dict(
            sql=sql,
            sql_pretty=sqlglot.parse_one(sql, read="trino").sql(dialect="trino", pretty=True),
            columns=columns,
            # The final SQL includes a projection the compiler cannot reconstruct
            # from these raw dimensions alone. Future edits and verified examples
            # use the SQL that actually produced the displayed output.
            spec=None,
            written=None,
            rows=rows,
            column_types=types,
            column_schema=ColumnSchema(columns=tuple(roles)),
        )
    ), effective
