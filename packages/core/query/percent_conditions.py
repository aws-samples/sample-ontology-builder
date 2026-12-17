"""Match a stated percentage of records with a ratio of two counts in an inner query."""

import re
from decimal import Decimal

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Condition, Measure, QuerySpec


def _plain_count(measure: Measure, allowed: set[str]) -> bool:
    fields = measure.model_dump(exclude_defaults=True).keys()
    return not (fields - allowed - {"aggregation", "table", "label"})


def holds_percentage(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, words: str, number: float
) -> bool:
    over = spec.over
    if over is None or "%" not in words:
        return False
    match = re.search(
        rf"\b(more than|greater than|less than|above|below)\s+{re.escape(f'{number:g}')}\s*%"
        r"\s+of\s+([^.;!?%]+?)\s+(?:have|has|with)\s+"
        r"(?:a\s+)?(?:non[- ]null\s+(.+?)|(.+?)\s+(?:filled in|not null))"
        r"(?:\s+value)?(?:[.(!?;]|$)",
        words,
        re.I,
    )
    if not match:
        return False
    direction = "<" if match[1].casefold() in {"less than", "below"} else ">"
    words_of_population = re.findall(r"[a-z0-9]+", match[2].casefold())
    population_names = {
        "".join(words_of_population[i:]).removesuffix("s") for i in range(len(words_of_population))
    }
    field_words = (match[3] or match[4]).strip().casefold()
    if len(field_words.split()) < 2:
        return False
    tables = {t.id: t for t in snapshot.tables}
    for comparison in over.compare:
        if comparison.op != direction or comparison.value is None:
            continue
        if Decimal(str(comparison.value)) * 100 != Decimal(str(number)):
            continue
        if not 0 <= comparison.measure < len(over.measures):
            continue
        ratio = over.measures[comparison.measure].derive
        if not ratio or ratio.op != "ratio" or ratio.other is None:
            continue
        if not all(0 <= i < len(over.measures) for i in (ratio.of, ratio.other)):
            continue
        numerator, denominator = over.measures[ratio.of], over.measures[ratio.other]
        if denominator.aggregation != "count" or not _plain_count(denominator, set()):
            continue
        if not denominator.table:
            continue
        name = denominator.table.rsplit(".", 1)[-1].replace("_", "").casefold().removesuffix("s")
        if name not in population_names:
            continue
        if numerator.aggregation != "count_distinct" or not _plain_count(
            numerator, {"column", "filters"}
        ):
            continue
        if len(numerator.filters) != 1 or not isinstance(
            condition := numerator.filters[0], Condition
        ):
            continue
        if condition.op != "is not null" or condition.table != numerator.table or condition.via:
            continue
        owner = tables.get(condition.table)
        if owner is None:
            continue
        named = [
            c.name
            for c in owner.columns
            if re.search(
                rf"\b{re.escape(field_words)}\b", re.sub(r"[_-]", " ", c.description or ""), re.I
            )
        ]
        if named != [condition.column]:
            continue
        if any(
            j.child_table == numerator.table
            and j.parent_table == denominator.table
            and len(j.pairs) == 1
            and j.pairs[0][0] == numerator.column
            and j.parent_unique
            and not j.parent_conditions
            and not j.aligned_on
            for j in snapshot.joins
        ):
            return True
    return False
