"""The metrics a document's word names otherwise than by the whole of it.

A document's definition is compared with the metrics its whole word names when the document is
registered (document_definitions.metrics_named); of a word no metric is named by, a question is
given what the document says. A word may be written with its abbreviation ("Cost per order (CPO)")
and is named by either. Found here, where a question reads the definition (document_definitions.
still_held): what the question is given of it stays as it was, and a question computing the metric
is asked which is meant, or told that a document defines the word (core.query.definition_choice).

A count of what a word names is called by it in every language, each with an ending of its own
("Damaged crate count", "破損箱数"). That a metric is one is said by what it computes, and what the
counts of a project are called by those of its whole tables (`MetricNames.counts`).
"""

import re
from collections import defaultdict
from functools import cached_property

from core.knowledge.definition_structure import StructuredDefinition, _counts_rows, compare
from core.knowledge.document_definitions import (
    _ENDINGS,
    Canon,
    DocumentDefinition,
    canonical,
    metrics_named,
)
from core.knowledge.figures_named import _rows_called
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.name_collisions import _initials, names_of
from core.knowledge.semantics import _norm

# A name and what stands in parentheses after it: "Cost per order (CPO)".
_IN_PARENTHESES = re.compile(r"(.*\S)\s*[(\uff08]([^()\uff08\uff09]+)[)\uff09]")
# Where a definition keeps a metric its structure tells it is not, or is.
_TOLD = {"different": "metrics", "equivalent": "equivalent"}


class MetricNames:
    """The valid metrics of a snapshot, by what names them besides a document's whole word."""

    def __init__(self, snapshot: KnowledgeSnapshot) -> None:
        self.snapshot = snapshot
        self.valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}

    @cached_property
    def _canon(self) -> Canon:
        return canonical(self.snapshot)

    @cached_property
    def _by_name(self) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
        """The metrics each name is one of, as the knowledge's concepts write it, and those it is
        one of without its plural's or its count's ending (document_definitions.named)."""
        whole: dict[str, set[str]] = defaultdict(set)
        ended: dict[str, set[str]] = defaultdict(set)
        for i, m in self.valid.items():
            for name in {self._canon(n) for n in names_of(m)}:
                whole[name].add(i)
                for short in _unended(name):
                    ended[short].add(i)
        return whole, ended

    def _named(self, form: str) -> set[str]:
        whole, ended = self._by_name
        name = self._canon(form)
        each = [whole.get(name, set()), ended.get(name, set())]
        return set().union(*each, *(whole.get(short, set()) for short in _unended(name)))

    def by_a_form(self, word: str) -> list[MetricKnowledge]:
        """The metrics one form of `word` names and the whole of it does not. In parentheses is an
        abbreviation only where the words before start with its letters, whatever the language:
        anything else is part of the name ("Cost per order (net)"). Two words of one short form
        are not one: a metric whose own name spells those letters otherwise ("Cost per opening")
        is not named by them."""
        written = _IN_PARENTHESES.fullmatch(_norm(word))
        if written is None or not _initials(short := written[2].strip(), written[1]):
            return []
        by_letters = {
            i
            for i in self._named(short)
            if not any(_initials(short, n) for n in names_of(self.valid[i]))
        }
        found = self._named(written[1]) | by_letters
        if not found:
            return []
        found -= {m.id for m in metrics_named(self.snapshot, word, self._canon)}
        return [m for i, m in self.valid.items() if i in found]

    def beside(self, d: DocumentDefinition) -> DocumentDefinition:
        """`d` compared with those metrics too, by its structure; pending of each where a
        calculation is held of it, which tells more (core.query.metrics_told). One held in its
        words alone is compared with none."""
        known = {*d.metrics, *d.equivalent, *d.pending}
        new = [m for m in self.by_a_form(d.word) if m.id not in known]
        if not new or not (d.structure or d.calculation):
            return d
        read = StructuredDefinition.model_validate(d.structure or {"mapped": False})
        held = d.calculation is not None and d.calculation.held is not None
        found = {"metrics": d.metrics, "equivalent": d.equivalent, "pending": d.pending}
        why = d.reasons
        for m in new:
            told = compare(read, m, self.snapshot)
            if told.outcome == "unrelated":
                continue
            # Another column of the same rows is measured only when a document is registered.
            at = "pending" if held else _TOLD.get(told.outcome, "pending")
            found[at] = [*found[at], m.id]
            why = why | {m.id: told.reason}
        return d.model_copy(update={**found, "reasons": why})

    @cached_property
    def _counts(self) -> dict[str, set[str]]:
        """What each metric that counts the rows of its table, or a key of them, is named."""
        return {
            i: {self._canon(n) for n in names_of(m)}
            for i, m in self.valid.items()
            if not m.divide_by
            and _counts_rows(self.snapshot, m.table, m.aggregation, m.target_column)
        }

    @cached_property
    def _count_endings(self) -> set[str]:
        """What a count is called after what it counts ("count" of "crate count", "数" of "箱数"):
        as the counts of every row of a table are, after what the catalog calls those rows. No
        list of them is kept, each language having its own."""
        found: set[str] = set()
        for i, names in self._counts.items():
            if self.valid[i].filters:
                continue
            of = StructuredDefinition(mapped=True, table=self.valid[i].table)
            for row in {self._canon(n) for n in _rows_called(self.snapshot, of)}:
                found |= {n[len(row) :] for n in names if n.startswith(row)}
        return found - {""}

    def counts(self, d: DocumentDefinition) -> list[str]:
        """The metrics that count what `d`'s word names, besides those it is compared with: called
        by the word, then as a count is. Only of a word a calculation is held of, which tells
        whether the metric counts the same rows (core.query.metrics_told.told_by_calculation)."""
        if d.calculation is None or d.calculation.held is None:
            return []
        word, known = self._canon(d.word), {*d.metrics, *d.equivalent, *d.pending}
        after = {
            i: {n[len(word) :] for n in names if n.startswith(word)} - {""}
            for i, names in self._counts.items()
            if i not in known
        }
        return [i for i, endings in after.items() if endings and endings & self._count_endings]


def _unended(name: str) -> set[str]:
    """A name (canonical) without each ending it may have beyond a word it is of."""
    return {name[: -len(e)] for e in _ENDINGS if name.endswith(e) and name != e}
