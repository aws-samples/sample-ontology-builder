"""What was read of a document's words before, kept where the document is analysed again.

A document's analysis reads every definition anew, and a model does not read one text twice
alike: of 403 paragraphs of 18 databases built twice, 13 once read right were asked about,
listed as a rule or left out the second time (2026-12-26). So what an earlier analysis read onto
the catalog, held to its words by every check, stands while what it was read from does:

- the same file of the same document, analysed for the same words of its editor, each quote
  of the definition still in the segment it cites (`_moved`);
- the columns it is computed by as they were: their type, what the source says of them, and the
  values it keeps rows by still among those they list (`ReadFrom`). What a model wrote of a
  column (its label, its description) changes with every analysis and tells nothing;
- the checks of now, which may be stricter than those it was read by: a structure is held to them
  again, and a calculation is one they held (`_whole`; document_calculation.CHECKS) or hold by
  what its readings wrote (application/documents/kept_answers), and still stands on what is known
  now (document_calculation.as_read).

Then, by the new analysis's own reading of the word (one whose rules are not read yet is read
by its sentence, and says what that said before): where it holds nothing, the earlier one
stands, unless it rests on a value its words do not say (`_assumed`: then what the new one
leaves open is a question, once answered by a guess). Where it means the same, or less, the
earlier one stands too, its candidate and whatever was decided of it with it. Where it says
more, it is read. Where it means another thing, the earlier one stands and what the new one
says is kept with it (DocumentDefinition.read_anew) for a person to choose: neither is likelier
to be right (three once wrong were read right the second time, four once right wrong), and what
was answered with is not changed in silence. What was read with a word that is not there in the
end as it was then gives way to the new reading (`_beside_each_other`), unless a person adopted
it: what was decided of it stands.

The new analysis is held to what the document works out in numbers (core.documents.
example_checks), and one before may not have been. Where that put other words for what a model
wrote (DocumentStatement.reworded), an earlier reading of words that are none of these is not kept
over them. Nor is any where the document works the word out otherwise than it rules
(DocumentDefinition.example_apart): which is meant is open, and what was read before is one of
the two.

Nothing is raised by it: a definition kept is the document's, not approved, as it was.
"""

from collections import defaultdict
from collections.abc import Callable, Collection, Container, Iterable, Iterator, Mapping, Sequence
from typing import Any

from core.documents.model import Document, DocumentAnalysis
from core.knowledge.date_parts import split
from core.knowledge.definition_structure import RecordedDefinition, settled
from core.knowledge.document_definitions import DocumentDefinition, ReadFrom, one_passage
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint, prose, word
from core.query.definition_meaning import Form, by_structure, compared, forms_of
from core.query.document_calculation import CHECKS, unsaid_values

type Column = tuple[str, str]


def file_of(document: Document) -> str:
    """What a document's words are read from: its file, and what its editor asked for."""
    return fingerprint([document.sha256 or document.file_version, document.instructions.strip()])


def with_basis(
    snapshot: KnowledgeSnapshot, document: Document, found: Iterable[DocumentDefinition]
) -> list[DocumentDefinition]:
    """Each definition with what it was read from, those of its words alone without."""
    columns = _columns(snapshot)
    file = file_of(document) if document.sha256 or document.file_version else ""

    def based(d: DocumentDefinition) -> DocumentDefinition:
        facts = _facts(columns, d)
        basis = ReadFrom(file=file, columns=facts) if file and facts else None
        return d if d.read_from == basis else d.model_copy(update={"read_from": basis})

    return [based(d) for d in found]


def kept(
    snapshot: KnowledgeSnapshot,
    document: Document,
    analysis: DocumentAnalysis,
    found: Sequence[DocumentDefinition],
    before: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
    text: Callable[[int], str | None],
    adopted: Container[str] = frozenset(),
) -> tuple[list[DocumentDefinition], list[DocumentDefinition]]:
    """What stands of `before`, the document's definitions as its analysis before registered
    them, and those of `found` of every other word. `others`: what the other documents define.
    `text`: the words of a segment of `analysis`. `adopted`: the candidates a person adopted."""
    file, columns, view = file_of(document), _columns(snapshot), with_field_columns(snapshot)
    moved = {
        key: [_moved(d, analysis, text) for d in stated]
        for key, stated in _by_word(before).items()
        if all(_as_it_was(d, file, columns) and _whole(view, d) for d in stated)
    }
    standing = {key: [d for d in stated if d] for key, stated in moved.items() if all(stated)}
    # Each is computed as it was: with what its document said of the other words then.
    then = [*(d for stated in standing.values() for d in stated), *others]
    now = _by_word(found)
    put_right = {prose(s.text) for s in analysis.statements if s.reworded}
    stand: list[DocumentDefinition] = []
    # Of the words the new analysis reads to something too, by what each that stands is computed.
    twice: dict[str, list[Form]] = {}
    for key, stated in standing.items():
        ours = [d for d in then if d not in stated]
        if not (forms := forms_of(snapshot, stated, ours)):
            continue
        again = now.get(key, [])
        # Its passage under another word now.
        elsewhere = [] if again else _of_its_passage(stated, now)
        if any(_shown_otherwise(those, stated, put_right) for those in (again, *elsewhere)):
            continue
        read = forms_of(snapshot, again, [*(d for d in found if d not in again), *others])
        if not again:
            # Read onto the catalog there: said by that one.
            if any(forms_of(snapshot, x, [*others]) for x in elsewhere):
                continue
        elif not read:
            if any(_assumed(view, d) for d in stated):
                continue
        elif (means := compared(view, read, forms)) == "more":
            continue
        else:
            # Its rules still to be read with it, its sentence says what it said before.
            if not any(d.calculation for d in again):
                sentence = by_structure(snapshot, stated)
                means = "same" if compared(view, read, sentence) == "same" else means
            anew = [_as_read(d) for d in again] if means in ("apart", "untold") else []
            stated = [stated[0].model_copy(update={"read_anew": anew}), *stated[1:]]
            if not any(d.candidate_id in adopted for d in stated):
                twice[key] = forms
        stand += stated
    return _beside_each_other(snapshot, stand, twice, found, others)


def _beside_each_other(
    snapshot: KnowledgeSnapshot,
    stand: list[DocumentDefinition],
    twice: Mapping[str, list[Form]],
    found: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
) -> tuple[list[DocumentDefinition], list[DocumentDefinition]]:
    """What stands of `stand` beside all there is in the end, and those of `found` of every other
    word. A calculation is read with what the words it names say: where one of those is another's
    now, or says more, a question could not read what was made with the one of before
    (document_calculation.as_read), and the new reading of its word is taken. `twice`: what each
    word that may give way to one was computed by beside all that might have stood."""
    while True:
        by = _by_word(stand)
        rest = [d for d in found if word(d.word) not in by]
        every = [*stand, *rest, *others]
        fell = {
            key
            for key in twice.keys() & by.keys()
            if forms_of(snapshot, by[key], [d for d in every if d not in by[key]]) != twice[key]
        }
        if not fell:
            return stand, rest
        stand = [d for d in stand if word(d.word) not in fell]


def _shown_otherwise(
    now: Sequence[DocumentDefinition], before: Sequence[DocumentDefinition], put_right: set[str]
) -> bool:
    """Whether what the document works out in numbers leaves nothing of `before` to stand (module
    doc). `put_right`: the words that were put for others in its new analysis."""
    said = {prose(d.meaning) for d in before}
    return any(d.example_apart or prose(d.meaning) in put_right - said for d in now)


# What a reading of a word says, as it is kept with the one that stands.
_READ = {"meaning", "quotes", "citations", "formula", "structure", "members", "calculation"}


def _as_read(d: DocumentDefinition) -> dict[str, Any]:
    return d.model_dump(mode="json", include=_READ, exclude_defaults=True)


def _by_word(stated: Iterable[DocumentDefinition]) -> dict[str, list[DocumentDefinition]]:
    found: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in stated:
        found[word(d.word)].append(d)
    return found


def _of_its_passage(
    stated: Sequence[DocumentDefinition], now: dict[str, list[DocumentDefinition]]
) -> list[list[DocumentDefinition]]:
    """The words the new analysis reads in the sentences of `stated`."""
    return [
        those
        for those in now.values()
        if one_passage([*stated, *those])
        and any(_within(p, q) for d in stated for p in d.quotes for o in those for q in o.quotes)
    ]


def _within(a: str, b: str) -> bool:
    a, b = _flat(a), _flat(b)
    return bool(a and b) and (a in b or b in a)


def _flat(words: str) -> str:
    return " ".join(words.split()).casefold()


def _as_it_was(d: DocumentDefinition, file: str, columns: dict[Column, ColumnKnowledge]) -> bool:
    """Whether what a definition was read from is there as it was. One of its words alone
    reads no column, and is what its document says."""
    facts = _facts(columns, d)
    if not facts:
        return True
    was = d.read_from
    return was is not None and was.file == file and was.columns == facts


def _whole(view: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    """Whether the checks of now read its structure whole, as those it was read by did, and are
    those its calculation was held to its words by."""
    if d.calculation is not None and d.calculation.held and d.calculation.checks != CHECKS:
        return False
    if not d.structure or not d.structure.get("mapped"):
        return True
    read = RecordedDefinition.model_validate(d.structure)
    now = settled(view, d.word, read)
    return now.mapped and now.code_labels == read.code_labels


def _moved(
    d: DocumentDefinition, analysis: DocumentAnalysis, text: Callable[[int], str | None]
) -> DocumentDefinition | None:
    """`d` cited where `analysis` holds its quotes; None where it does not hold them all."""
    at = {n for c in d.citations if (n := c.rpartition("/segment-")[2]).isdecimal()}
    words = {n: _flat(text(n) or "") for n in sorted(map(int, at))}
    quotes = [q for q in map(_flat, d.quotes) if q]
    if not quotes or not all(any(q in said for said in words.values()) for q in quotes):
        return None
    cited = [n for n, said in words.items() if any(q in said for q in quotes)]
    own = f"document:{d.document_id}#analysis-{analysis.version}/segment-"
    return d.model_copy(update={"citations": [f"{own}{n}" for n in cited]})


def _assumed(view: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    """Whether a definition read as a structure keeps rows by a value its words do not say. (A
    calculation was held to its words, value by value, when it was read.)"""
    read = {} if d.calculation is not None and d.calculation.held else d.structure or {}
    values = [(t, c, v) for (t, c), those in _read_of(read).items() for v in those]
    return bool(unsaid_values(view, values, "\n".join([d.word, d.meaning, *d.quotes])))


def _columns(snapshot: KnowledgeSnapshot) -> dict[Column, ColumnKnowledge]:
    return {(t.id, c.name): c for t in with_field_columns(snapshot).tables for c in t.columns}


def _facts(columns: dict[Column, ColumnKnowledge], d: DocumentDefinition) -> dict[str, str]:
    """What the reading of a definition rests on, by the columns it is computed by. A part of a
    date is the date's own column's, whose values it is none of."""
    held: dict[Column, set[str]] = defaultdict(set)
    for (table, name), values in _read_by(d).items():
        if (table, name) not in columns and (part := split(name)) is not None:
            name, values = part[0], set()
        held[table, name] |= values
    return {".".join(at): _fact(columns.get(at), values) for at, values in held.items()}


def _fact(column: ColumnKnowledge | None, values: Collection[str]) -> str:
    """What of a column a reading of it rests on; none of one that is not there."""
    if column is None:
        return ""
    listed = sorted({*values} & {*column.values})
    return fingerprint([column.type, column.source_description, listed])


def _read_by(d: DocumentDefinition) -> dict[Column, set[str]]:
    """The columns a definition is computed by, each with the values it keeps rows by."""
    if d.calculation is not None and d.calculation.held:
        return _read_of(d.calculation.held)
    read = _read_of(d.structure) if d.usable or d.metrics or d.equivalent else {}
    for at in d.named if d.formula else []:
        read.setdefault((at[0], at[1]), set())
    return read


def _read_of(part: Any) -> dict[Column, set[str]]:
    found: dict[Column, set[str]] = defaultdict(set)
    for table, column, values in _places(part):
        found[table, column] |= {*values}
    return dict(found)


def _places(part: Any) -> Iterator[tuple[str, str, list[str]]]:
    """Each column a stored structure or calculation reads, with what it compares it with."""
    if isinstance(part, list):
        for x in part:
            yield from _places(x)
    if not isinstance(part, dict):
        return
    table, value = part.get("table"), part.get("value")
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    for name in ("column", "other", "time_column"):
        if isinstance(table, str) and isinstance(part.get(name), str):
            yield table, part[name], values if name == "column" else []
    mapped = part.get("mapped")
    if isinstance(mapped, dict) and isinstance(of := mapped.get("column"), dict):
        yield of["table"], of["column"], [n["value"] for n in mapped.get("numbers", [])]
    for x in part.values():
        yield from _places(x)
