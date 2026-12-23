"""The rules of a document a question names, all of them, as what its name means.

"Using our Evidence Backup Policy, which cases ..." asks by a document. Its analysis keeps
each of its rules, the numbers in them with it, but no word (term) any of them is of: none
was a definition a question finds (application.knowledge.document_definitions.
definitions_of), and a policy read and searched right was asked back every time it was
asked by (2026-12-23: 7 of 7; the same policy written into the question was computed right,
3 of 3). Here the document's name is the word, and what it means is what the document says
from the first of its rules to the last, as it is written: no rule left out, nor the words
between them that name what each is of ("Plan A: use pattern similarity ..."), none in the
reading model's words. It is the document's, as its other definitions are: read for the
question that names it, source-based, not approved, and said so in the answer. No model
reads anything here.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import PurePath

from core.documents.model import Document, DocumentAnalysis, Segment
from core.knowledge.document_definitions import DocumentDefinition, canonical, said_at
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.name_collisions import names_of as metric_names

# The most a question is given of one document (about three pages of rules). Past it the
# document is a book: a question is of some of its rules, and which ones its name does not
# say, so it stands for none (never for a part of them, which would read as the whole).
MOST_CHARACTERS = 6_000

# What a file's name writes between its words, and a version or a date at either end of it.
_MARKS = re.compile(r"[-_\s]+")
_VERSION = re.compile(r"v?\d+(?:\.\d+)*", re.I)
# Where a paragraph ends.
_BREAK = re.compile(r"\n[ \t]*\n")
# The shortest name of one word, in a script that writes its words together.
_COMPOUND = 4


def names_of(document: Document) -> list[str]:
    """What a question may call the document by: its file's name and the title it came with,
    as words, without a version or a date at their ends. One word of a script that spaces
    its words ("policy", "orders"), or a short one of another ("정책"), is anyone's word and
    no document's name."""
    found = []
    for written in (PurePath(document.name).stem, document.source.title if document.source else ""):
        words = [w for w in _MARKS.split(written) if w]
        while words and _VERSION.fullmatch(words[-1]):
            words.pop()
        while words and _VERSION.fullmatch(words[0]):
            words.pop(0)
        name = " ".join(words)
        if len(words) > 1 or (len(name) >= _COMPOUND and not name.isascii()):
            found.append(name)
    return list(dict.fromkeys(found))


def named_in(
    snapshot: KnowledgeSnapshot, documents: Iterable[Document], question: str
) -> list[tuple[str, Document]]:
    """The published documents whose name the question says, each with that name: none whose
    name is the knowledge's own of something it holds (a metric, a term, a table, a
    concept), which is what a question asks of, not by."""
    canon = canonical(snapshot)
    known: set[str] | None = None
    found = []
    for document in documents:
        if document.analysis_version is None:
            continue
        for name in names_of(document):
            if said_at(snapshot, name, question, exact=True) is None:
                continue
            if known is None:
                known = {canon(word) for word in _known(snapshot) if word.strip()}
            if canon(name) not in known:
                found.append((name, document))
                break
    return found


def _known(snapshot: KnowledgeSnapshot) -> Iterable[str]:
    for metric in snapshot.metrics:
        yield from metric_names(metric)
    for term in snapshot.terms:
        yield from (term.term, *term.synonyms)
    for table in snapshot.tables:
        yield from (table.name, table.label)
    for concept in snapshot.concepts:
        yield from (concept.name, concept.label, *concept.synonyms)


def pages_of_rules(analysis: DocumentAnalysis) -> list[int]:
    """The segments its rules are written in, in order: none when it states none."""
    return sorted({s.evidence.segment for s in analysis.statements if s.kind == "rule"})


def rule_set(
    name: str, document: Document, analysis: DocumentAnalysis, segments: Mapping[int, Segment]
) -> DocumentDefinition | None:
    """What `document` says from its first rule to its last (each segment's, pages_of_rules),
    as the definition of `name`. None where it states no rule, or more than a question is
    given (MOST_CHARACTERS), or a rule is not where its analysis found it in `segments`:
    never a part of its rules."""
    spans: dict[int, list[tuple[int, int]]] = defaultdict(list)
    rules = [s.evidence for s in analysis.statements if s.kind == "rule"]
    for rule in rules:
        page = segments.get(rule.segment)
        if page is None or page.text[rule.start : rule.end] != rule.quote:
            return None
        spans[rule.segment].append((rule.start, rule.end))
    said = [_stretch(segments[index], spans[index]) for index in sorted(spans)]
    meaning = "\n\n".join(text for text in said if text)
    if not meaning or len(meaning) > MOST_CHARACTERS:
        return None
    at = f"document:{document.id}#analysis-{analysis.version}/segment-"
    return DocumentDefinition(
        word=name,
        meaning=meaning,
        document_id=document.id,
        document_name=document.name,
        citations=[f"{at}{index}" for index in sorted(spans)],
        quotes=[rule.quote for rule in rules],
        rules=len(rules),
    )


def _stretch(page: Segment, rules: list[tuple[int, int]]) -> str:
    """A page's text from the paragraph of its first rule to that of its last: what the
    code wrote between them for a picture (Segment.generated) left out, unless a rule is
    read of it (a scanned page)."""
    text = page.text
    first, last = min(start for start, _ in rules), max(end for _, end in rules)
    start = max((m.end() for m in _BREAK.finditer(text, 0, first)), default=0)
    after = _BREAK.search(text, last)
    end = after.start() if after is not None else len(text)
    kept, at = [], start
    for made in sorted(page.generated, key=lambda g: g.start):
        if made.end <= at or made.start >= end:
            continue
        if any(a < made.end and made.start < b for a, b in rules):
            continue
        kept.append(text[at : max(at, made.start)])
        at = made.end
    return "".join([*kept, text[at:end]]).strip()
