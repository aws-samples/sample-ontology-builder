"""Question-specific prompt detail. The approved execution snapshot is never changed."""

from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Any

from core.knowledge.chosen_dates import among_of
from core.knowledge.date_parts import own_name
from core.knowledge.json_columns import FieldColumn, field_columns
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.sql import row_rules, with_row_rules
from core.query.grounding import requirements
from core.query.held import computed_from
from core.query.linking import Bm25, restricted, said, tokens
from core.query.seeds import Seeds

# A description an answer prompt carries per column; a longer one is cut.
SHOWN_DESCRIPTION = 1000


def description_shown(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, column: ColumnKnowledge
) -> dict[str, Any]:
    """A column's description as the answer prompts (intent.catalog, direct.catalog)
    show it: every column's on a source an approved context describes, a JSON field's
    explicit dictionary entry, and a code column's (its role a code, or its values
    labelled or of a code list). Beside it, the document its codes' meanings are of: the
    description was written before the document was read, and may say no one knows them;
    and what the documents say of the column by its name (documents_say).
    The reader sees only their columns (firewall.visible)."""
    coded = column.role == "code" or bool(column.value_labels) or bool(column.code_domain)
    by: dict[str, Any] = documents_say(snapshot, table.id, column.name)
    if column.value_labels:
        by |= labels_from(snapshot, table.id, column.name)
    if column.description and (
        table.source_id in snapshot.source_context or coded or isinstance(column, FieldColumn)
    ):
        if isinstance(column, FieldColumn) and column._document_citation:
            return {
                "description": column.description[:SHOWN_DESCRIPTION],
                "source_document": column._document_citation,
                **by,
            }
        return {"description": column.description[:SHOWN_DESCRIPTION], **by}
    return by


# How much of what a source says of one column is shown: of a JSON column it says all its fields.
SHOWN_SOURCE = 4000


def source_says(column: ColumnKnowledge) -> dict[str, str]:
    """What the source itself says of a column (its comment there), as a reading of a document's
    definition is shown it: no words of the analysis, which may be a guess. A JSON field's
    stand with those of the column it is in."""
    if isinstance(column, FieldColumn) or not column.source_description.strip():
        return {}
    return {"source_says": column.source_description[:SHOWN_SOURCE]}


# How a document is said to a person kept from part of the data, who may not open it.
A_DOCUMENT = "a document"


def documents_say(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> dict[str, Any]:
    """What the documents say of a column by its own name, each with whose words they are: beside
    what the catalog and its source say of it, in the place of neither
    (knowledge/columns_told)."""
    told = snapshot._document_columns.get(f"{table_id}.{column}")
    if told and snapshot._scoped:
        told = [{**each, "document": A_DOCUMENT} for each in told]
    return {"document_says": told} if told else {}


def _told_words(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> list[str]:
    """What the documents say of a column, as its own words are looked in for a question's."""
    told = snapshot._document_columns.get(f"{table_id}.{column}", [])
    return [each["says"][:300] for each in told]


def labels_from(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> dict[str, str]:
    """The document a column's value labels are of, as an answer prompt says it; nothing
    where no document gave them."""
    told = snapshot._document_labels.get(f"{table_id}.{column}")
    if told and snapshot._scoped:
        told = A_DOCUMENT
    return {"value_labels_from": told} if told else {}


def read_for_question(term: TermKnowledge) -> bool:
    """A document's definition added for one question (definition_choice.document_terms,
    by the question saying its word): not the knowledge's, so never kept past it."""
    return term.added_by == "document" and term.source.startswith("document:")


def named(words: Iterable[str], question: str) -> bool:
    return any(said(word, question.casefold()) for word in words if word.strip())


def rule_tables(snapshot: KnowledgeSnapshot, seeds: Iterable[str]) -> set[str]:
    """Mandatory visible policy dependencies are never optional retrieval neighbours."""
    known = {table.id: table for table in snapshot.tables}
    selected = set(seeds) & known.keys()
    pending = list(selected)
    while pending:
        rules = row_rules(snapshot, known[pending.pop()])
        for rule in rules.inherited:
            for table in (*rule.read, *rule.marks, rule.parent):
                if table.id in known and table.id not in selected:
                    selected.add(table.id)
                    pending.append(table.id)
    return selected


# What a table shown by its keys keeps (lean linking, Linked.whole) of the columns and
# metrics its words match, the closest first: a whole table keeps 12 and 4.
LEAN_COLUMNS = 4
LEAN_METRICS = 2
# A code column shown at all is shown with what its codes mean, where they are this few: one
# shown without them reads as one whose codes nobody knows, and the person is asked for them
# (2026-12-24: a claim's states, listed in the handbook, were asked back).
CODES_ALWAYS = 12


# A category of so few values keeps them all where its table is shown whole or its name was
# asked for: shown without them it reads as one whose values nobody knows, and the person is
# asked for them (2026-12-24: a claim's JSON field holding 'true' or 'false'). Of a longer
# list, the values the question names.
FEW_VALUES = 12


def needed_tables(snapshot: KnowledgeSnapshot, seeds: Iterable[str], question: str) -> set[str]:
    """Connect selected resources by shortest known paths; do not add every neighbour."""
    known = {table.id for table in snapshot.tables}
    roots = set(seeds) & known
    for term in snapshot.terms:
        if named([term.term, *term.synonyms], question) or read_for_question(term):
            roots.update(ref.table for ref in term.refers if ref.table in known)
            # What the code computes its definition from, whether or not its words name it.
            roots.update(computed_from(term).keys() & known)
    graph: dict[str, set[str]] = defaultdict(set)
    for join in snapshot.joins:
        if join.child_table in known and join.parent_table in known:
            graph[join.child_table].add(join.parent_table)
            graph[join.parent_table].add(join.child_table)
    selected = set(roots)
    # Short paths between actual candidates are useful; unrelated fanout is not.
    for root in sorted(roots):
        queue: deque[tuple[str, tuple[str, ...]]] = deque([(root, (root,))])
        visited = {root}
        while queue:
            node, path = queue.popleft()
            if node != root and node in roots:
                selected.update(path)
                continue
            for neighbour in sorted(graph[node] - visited):
                visited.add(neighbour)
                queue.append((neighbour, (*path, neighbour)))
    from core.query.service_choice import region_copies

    # A service's region copies of a table needed are needed beside it (region_copies).
    selected |= region_copies(snapshot, selected)
    return rule_tables(with_row_rules(snapshot), selected)


def joined_columns(snapshot: KnowledgeSnapshot) -> dict[str, set[str]]:
    """Each table's columns a compact catalog never leaves out: the parts of every join it
    is on (to a table shown or not), of every pair kept as a join candidate
    (unconfirmed_pairs), and of every column set counted unique (unique_sets: a key struct
    the importer flattened, id_model, id_code, ...). Left out, the model reads a table
    with no way to its parent (a device table shown with its customer and model only,
    its firmware and patch level pruned)."""
    found: dict[str, set[str]] = defaultdict(set)
    for join in snapshot.joins:
        for child, parent in join.pairs:
            found[join.child_table].add(child)
            found[join.parent_table].add(parent)
    for pair in snapshot.unconfirmed_pairs:
        found[pair.table].add(pair.column)
        found[pair.other_table].add(pair.other_column)
    for table in snapshot.tables:
        for unique in table.unique_sets:
            found[table.id].update(unique)
    return found


def _read_from(table: TableKnowledge, wanted: set[str], snapshot: KnowledgeSnapshot) -> set[str]:
    """The columns of `table` that what is `wanted` and is none of them is read from: the JSON
    of a field, or of one whose codes a document explains, the date of a part, and the dates one is
    chosen among."""
    own = {c.name for c in table.columns}
    dates = {own_name(table, name) for name in wanted - own} & own
    chosen = (among_of(table, name) for name in wanted - own)
    dates |= {c.name for found in chosen if found is not None for c in found[1]}
    if not any(c.json_fields for c in table.columns):
        return dates
    return dates | {
        source.name
        for name, (source, _) in field_columns(table).items()
        if name not in own and (name in wanted or f"{table.id}.{name}" in snapshot._document_labels)
    }


def detail(
    snapshot: KnowledgeSnapshot,
    tables: Iterable[str],
    question: str,
    *,
    compact: bool = False,
    seeds: Seeds | None = None,
    found: Seeds | None = None,
    whole: Iterable[str] = (),
) -> KnowledgeSnapshot:
    """Keep relevant definitions, category values and source requirements with schemas.
    Every seed (core.query.seeds: an item named by an approved name) is kept with its
    tables, past BM25's few per table; an item the knowledge search `found` is kept
    where its table is shown, and only the tables it names are added. Compact, a table
    in `whole` (one the question was found to be about) keeps every column still; the
    others, the tables only joined through or kept by a rule, their keys and the columns
    asked for."""
    snapshot = with_row_rules(snapshot)
    named_seeds = (seeds or Seeds()).within(snapshot)
    searched = (found or Seeds()).within(snapshot)
    keep = rule_tables(snapshot, {*tables, *named_seeds.table_ids(snapshot), *searched.tables})
    seeds = named_seeds | searched
    required_terms = {term["term"] for term in requirements(snapshot, question)}
    metrics = [
        metric for metric in snapshot.metrics if metric.table in keep and metric.status == "valid"
    ]
    ranking = Bm25(
        {m.id: tokens(" ".join([m.name, m.label, *m.synonyms, m.description])) for m in metrics}
    ).rank(question)
    scored = dict(ranking)
    by_table: dict[str, list[MetricKnowledge]] = defaultdict(list)
    for metric in metrics:
        by_table[metric.table].append(metric)
    shown_whole = set(whole)
    selected_metrics = {
        m.id
        for table_id, rows in by_table.items()
        for m in sorted(rows, key=lambda m: (-scored[m.id], m.id))[
            : LEAN_METRICS if compact and shown_whole and table_id not in shown_whole else 4
        ]
    }
    selected_metrics.update(
        m.id for m in metrics if named([m.name, m.label, *m.synonyms], question)
    )
    selected_metrics.update(m.id for m in metrics if m.id in seeds.metrics)
    by_id = {metric.id: metric for metric in snapshot.metrics}
    pending = list(selected_metrics)
    while pending:
        metric = by_id[pending.pop()]
        dependencies = {metric.divide_by} if metric.divide_by else set()
        for pair in snapshot.definition_pairs:
            if pair.decided and metric.id in pair.metrics:
                dependencies.update(pair.metrics)
        for dependency in sorted(dependencies - selected_metrics):
            if dependency in by_id:
                selected_metrics.add(dependency)
                pending.append(dependency)
                keep.add(by_id[dependency].table)
    keep = rule_tables(snapshot, keep)
    # Metric dependencies can add tables, then their policy dependencies add more.
    # Their default scopes and filter columns are mandatory prompt detail too.
    terms = [
        term
        for term in snapshot.terms
        if term.term in required_terms
        or term.term in seeds.terms
        or named([term.term, *term.synonyms], question)
        # A document's definition read for this question: its word was found said in it
        # (definition_choice, however it is spaced), so its definition is shown.
        or read_for_question(term)
        # A person's default scope or default filter holds over every question reading
        # its tables, named or not: the model writing SQL must see the condition.
        or (
            (term.default_scope or term.default_filter)
            and any(ref.table in keep for ref in term.refers)
        )
    ]
    shown = restricted(snapshot, keep)
    shown.terms = sorted(terms, key=lambda term: term.term)
    shown.metrics = sorted((by_id[id] for id in selected_metrics), key=lambda metric: metric.id)
    shown.code_sets = [
        code_set
        for code_set in shown.code_sets
        if code_set.columns
        and named([code_set.id, code_set.name, *(value for _, value in code_set.key)], question)
    ]
    fields: dict[str, set[str]] = defaultdict(set)
    values: dict[str, set[str]] = defaultdict(set)
    for table in shown.tables:
        rules = row_rules(snapshot, table)
        for column, hidden in rules.own:
            if not hidden:
                fields[table.id].add(column.name)
                if column.excludes_rows_when is not None:
                    values[f"{table.id}.{column.name}"].add(column.excludes_rows_when)
        for rule in rules.inherited:
            if rule.hidden:
                continue
            for join in (*rule.joins, *rule.partners):
                for child, parent in join.pairs:
                    fields[join.child_table].add(child)
                    fields[join.parent_table].add(parent)
                for column_name, value in join.parent_conditions:
                    fields[join.parent_table].add(column_name)
                    values[f"{join.parent_table}.{column_name}"].add(value)
                if join.aligned_on:
                    fields[join.child_table].add(join.aligned_on[0])
                    fields[join.parent_table].add(join.aligned_on[1])
            for marked in rule.marks:
                fields[marked.id].update(marked.key_columns)
                for column in marked.columns:
                    if column.excludes_rows_when is not None:
                        fields[marked.id].add(column.name)
                        values[f"{marked.id}.{column.name}"].add(column.excludes_rows_when)
    for metric in shown.metrics:
        fields[metric.table].update(c for c in (metric.target_column, metric.time_column) if c)
        for condition in metric.filters:
            fields[metric.table].add(condition.column)
            values[f"{metric.table}.{condition.column}"].update(
                condition.value if isinstance(condition.value, list) else [condition.value]
            )
    for term in terms:
        for ref in term.refers:
            if ref.table and ref.column:
                fields[ref.table].add(ref.column)
                values[f"{ref.table}.{ref.column}"].update(ref.values)
        for table_id, computed in computed_from(term).items():
            fields[table_id] |= computed
    for table_id, joined in joined_columns(snapshot).items():
        fields[table_id] |= joined
    for column_id in seeds.columns:
        table_id, column_name = column_id.rsplit(".", 1)
        fields[table_id].add(column_name)
    coded: dict[str, set[str]] = defaultdict(set)
    # The columns shown with what the documents say of them: as with their descriptions.
    lines: list[str] = []
    tables_shown = []
    whole = set(whole)
    for table in sorted(shown.tables, key=lambda table: table.id):
        lean = compact and table.id not in whole
        important = fields[table.id] | set(table.key_columns) | set(table.latest_partition)
        if not lean:
            important.update(c.name for c in table.columns if c.role in {"identifier", "time"})
        important.update(
            c.name for c in table.columns if named([c.name, c.label, *c.synonyms], question)
        )
        # A column whose codes a document explains: what the document says of the figure asked
        # is a condition on it, in the words of its codes.
        important.update(
            c.name for c in table.columns if f"{table.id}.{c.name}" in snapshot._document_labels
        )
        important |= _read_from(table, important, snapshot)
        told = {c.name: _told_words(snapshot, table.id, c.name) for c in table.columns}
        ranked_columns = Bm25(
            {
                c.name: tokens(
                    " ".join([c.name, c.label, *c.synonyms, c.description[:300], *told[c.name]])
                )
                for c in table.columns
            }
        ).rank(question)
        # A table shown by its keys (lean, not one the question is about) keeps fewer of
        # the columns its words match: the closest ones, as a whole table keeps twelve.
        keyed = lean and bool(whole)
        matched = {
            c.name for c in table.columns if named([c.name, c.label, *c.synonyms], question)
        } | {name for name, score in ranked_columns[: LEAN_COLUMNS if keyed else 12] if score > 0}
        important |= matched
        columns = []
        for column in table.columns:
            kept = column.name in important
            # A key or join part of a table shown by its keys is its name and type only;
            # its description and values are for a column the question's words match.
            described = kept and (not keyed or column.name in matched)
            relevant_values = [
                value
                for value in column.values
                if value in values[f"{table.id}.{column.name}"] or named([value], question)
            ]
            if relevant_values:
                important.add(column.name)
                kept = True
            # A short code table whole; a long one, the codes the question or its
            # definitions name (by code, meaning or screen label), as a code list is cut.
            # A question saying a value's meaning or screen label keeps its column.
            used = values[f"{table.id}.{column.name}"]
            said_labels = {
                code
                for code, label in column.value_labels.items()
                if named([code, label.meaning, label.display], question)
            }
            labels = {
                code: label
                for code, label in column.value_labels.items()
                if len(column.value_labels) <= 40 or code in used or code in said_labels
            }
            if said_labels:
                important.add(column.name)
                kept = True
            if lean and not kept:
                continue
            if said_labels or relevant_values:
                described = True
            if described and told[column.name]:
                lines.append(f"{table.id}.{column.name}")
            if (
                (not lean or column.name in matched)
                and column.role in {"dimension", "code"}
                and not column.code_domain
                and len(column.values) <= FEW_VALUES
            ):
                relevant_values = column.values
            if column.code_domain:
                coded[column.code_domain].update(values[f"{table.id}.{column.name}"])
            columns.append(
                column.model_copy(
                    update={
                        "description": column.description if described else "",
                        "source_description": column.source_description if described else "",
                        "synonyms": column.synonyms if described else [],
                        "values": relevant_values,
                        # What tells its values apart goes with them.
                        "value_fills": column.value_fills if relevant_values else {},
                        "value_labels": labels if described or len(labels) <= CODES_ALWAYS else {},
                    }
                )
            )
        tables_shown.append(table.model_copy(update={"columns": columns}))
    shown.tables = tables_shown
    shown._document_columns = {at: snapshot._document_columns[at] for at in lines}
    shown.code_domains = [
        domain.model_copy(
            update={
                "values": {
                    code: label
                    for code, label in sorted(domain.values.items())
                    if len(domain.values) <= 40
                    or code in coded[domain.id]
                    or named([code, label], question)
                }
            }
        )
        for domain in shown.code_domains
    ]
    if snapshot._source_context:
        view = snapshot._source_context
        term_names = {term.term for term in terms}
        selected_terms = [term for term in view.get("terms", []) if term["term"] in term_names]
        collections = {c["id"] for term in selected_terms for c in term.get("collections", [])}
        shown._source_context = {
            "tables": {id: value for id, value in view.get("tables", {}).items() if id in keep},
            "terms": selected_terms,
            "collections": [
                c
                for c in view.get("collections", [])
                if c["id"] in collections
                or set(c.get("tables", [])) & keep
                or named([c["name"]], question)
            ],
        }
    return shown
