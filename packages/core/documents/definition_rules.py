"""The rules of a document that bear on one definition of it, as they are given to who reads
its calculation (core.query.document_calculation).

A figure is said in one sentence, and what it counts, leaves out or takes for a value nobody
wrote down in others, pages away and of no word of the figure's. Which rule bears on what was
read once with the document (core.documents.bearings): here are those of one definition, whole
and in the document's order, so that each can be answered for. A question is given more, by
what its words name in turn (given_rules.computed_with), as much as fits: nothing hangs there
on a rule left out being known to be.

Another document may change it: a memo says from which day a handbook's figure is counted
otherwise, in rules of its own words (`rules_saying`). One that defines the word itself rules
of it as of its own definition, and those rules seldom say it again: "two moves of one day are
one" hung on what a memo calls a distance, and a guide's reading of that distance, given only
the rules that say the word, summed every move (2026-12-24). They are asked of its bearings
(`rules_on`'s `beside`), as its own reading asks them. One that says the word and is of another
its document defines is told as that (`Rule.about`): "clean it at a loss of 5%, or 30 days after
the last time" is when a cleaning is due, and no part of what a glossary calls the loss to clean
at; read as one, the 30 days were added to it (2026-12-25). Not where what it is of are kinds of
the word itself: a memo that works one example by the old way and one by the new defines both,
and its rules of the word hang on them. Told as another word's, what the memo changes was taken
for no part of the figure it changes (`Rule.kinds`, 2026-12-26). Such a rule need not say the word
where the sentence before it does ("The nights on a cot are counted too": `_goes_on_from`).

A reading that takes a limit from one of its rules is given whatever else is ruled by that limit
(`rules_limiting`). "A stay of under 3 nights is not counted, nor one called off" was placed on
the year's figure alone, and the figure of one stay, which another rule gave the 3 nights, was
made with those called off (2026-12-27).

How rows that repeat are counted is said of the rows, and not of one figure (`rules_of_rows`). "A
bird ringed again is no new bird" was placed on seven of the figures that count the ringed ones
and not on the eighth, which counted those twice (2026-12-28).

A definition is no rule, and is given to another as one where it takes rows from it (`_no_class`).
"Good: a tenth worn at most. Worn: more than that. One that ran under 5 hours is given no grade
but is New" are three definitions, and which rule bears on what is asked of rules: Good was read
without the 5 hours, and held every belt that had hardly run (2026-12-27). A handbook may say so
under a heading that is the scale's own word, and no rule of how it goes by (`scales`): its
classes are cut out of one sentence, "over 20 it is lively, under 5 quiet", and of what those
numbers are the word alone says (2026-12-29).
"""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence, Set
from decimal import Decimal
from types import MappingProxyType
from typing import NamedTuple

from core.documents.bearings import BEARING, DocumentBearings, Role
from core.documents.extract import heading_word
from core.documents.given_rules import plain
from core.documents.model import DocumentStatement

# A number that words write of something, with the first letter of what it is of.
type LimitSaid = tuple[Decimal, str]
_LIMIT = re.compile(r"(?<![\w.])(\d+(?:,\d{3})*(?:\.\d+)?)[\s-]*([^\W\d_]|%)")


class Rule(NamedTuple):
    """A rule as the document's analysis says it, and the document's own words where those
    are others."""

    says: str
    quote: str = ""
    # The name of its document, where that is not the definition's own.
    of: str = ""
    # What its document states it of, where the definition is neither that nor says it: it is a
    # rule of that, and says this one's word in passing.
    about: str = ""
    # The same, where each of those is the definition's word told apart ("load by the old way")
    # and the rule, or the sentence it goes on from, says the word by its own name: it may be a
    # rule of the word itself.
    kinds: str = ""
    # Whether its document says by it which rows the definition counts, or which of those that
    # repeat (`of_its_rows`): whoever asks is told of no row that it takes away.
    counts: bool = False
    # Whether its document says by it a step of the computing (`of_steps`): the unit values are
    # kept in, what one comes to in another, a limit, which goes before which.
    steps: bool = False
    # Whether it is so of the definition's word whatever is asked (`always_so`): a reading that
    # leaves it to whoever asks is asked of that.
    always: bool = False
    # Whether it is what defines the word it is of (`about`), and was not merely placed on it by
    # who read the document: "cleaning is due at a loss of 5%, or after 30 days" is of cleaning.
    defines: bool = False
    # What it stands under in the definition's own document (`under_headings`): one may say itself
    # that it is of a part of that document alone.
    at: str = ""
    # What its paragraph says there before the words quoted of it (passages.said_before). It is
    # shown with them and is no part of `words`: what a reading writes is held to the rule alone.
    before: str = ""

    def words(self) -> str:
        return f"{self.says}\n{self.quote}" if self.quote else self.says

    def shown(self) -> str:
        """The document's own words of it as who reads it is given them."""
        return f"{self.before}{self.quote or self.says}" if self.before else self.quote

    def kept_by(self) -> tuple[str | bool, ...]:
        """What of it a reading is kept by. Not whether it is so whatever is asked: of the readings
        kept before that was looked at, those that left such a rule to whoever asks are read again
        (ReadCalculation.left_again), and no other. Nor whether it defines what it is of: that is
        looked at in what a reading writes, and says nothing to who writes it."""
        given = self[: self._fields.index("always")]
        placed = self[self._fields.index("at") :]
        return (*given, *placed) if any(placed) else given


class Scale(NamedTuple):
    """A word defined under the heading that is that word, and its classes: the others defined
    there, one of them what is given none."""

    word: str
    # The statements that define it there, those that define the others, and those of them that
    # say what is given no class.
    own: list[DocumentStatement]
    classes: list[DocumentStatement]
    none: list[DocumentStatement]


def scales(statements: Sequence[DocumentStatement], headings: Mapping[int, str]) -> list[Scale]:
    """The scales a document tells under their own headings. `headings`: what each segment of it
    stands under."""
    under: dict[str, list[DocumentStatement]] = defaultdict(list)
    for s in statements:
        if s.term.strip() and (title := headings.get(s.evidence.segment, "").strip()):
            under[title].append(s)
    found = []
    for title, those in under.items():
        word = heading_word(title)
        names = {plain(word), plain(word.partition("(")[0])}
        own = [s for s in those if plain(s.term) in names]
        classes = [s for s in those if s.kind == "definition" and plain(s.term) not in names]
        none = [s for s in classes if s.shape is not None and s.shape.negated]
        given = {plain(s.term) for s in classes} - {plain(s.term) for s in none}
        if own and none and len(given) > 1:
            found.append(Scale(own[0].term.strip(), own, classes, none))
    return found


def rules_on(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings,
    words: Collection[str],
    said: Collection[str],
    beside: Collection[str] = (),
    headings: Mapping[int, str] = MappingProxyType({}),
    itself: Collection[str] = (),
) -> list[Rule]:
    """The rules of a document that bear on what defines one of `words`, or on a rule that
    does, and those of everything it defines; with them each rule no reading placed, which may
    be one. What the analysis says of a definition past the words quoted of it (`said`, given
    beside them) is a rule of it too. None where the document states none of `words`.

    `beside`: words read as another document defines them. What this one rules of its own
    definition of one is ruled of that word; the definition is no rule of the other, and which
    of the two holds is their owner's to say. `headings`: what each segment stands under.
    `itself`: which of `words` the definition is of, and not only names."""
    asked, also = {plain(w) for w in words}, {plain(w) for w in beside}
    of = _no_class(statements, bearings, headings, {plain(w) for w in itself})
    for b in bearings.bearings:
        for thing in b.on:
            of[thing].append(b.statement)
    stated = [s for s in statements if s.term.strip() and plain(s.term) in asked | also]
    met = dict.fromkeys(s.id for s in stated)
    if not met:
        return []
    ahead = list(met)
    for thing in ahead:  # what it finds is looked up in its turn
        for rule in of[thing]:
            if rule not in met:
                met[rule] = None
                ahead.append(rule)
    taken = {*met, *(b.statement for b in bearings.bearings if b.every), *bearings.unread}
    taken -= {s.id for s in stated if s.kind not in BEARING and plain(s.term) not in asked}
    return _given([s for s in statements if s.id in taken], said)


def _no_class(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings,
    headings: Mapping[int, str],
    itself: Collection[str],
) -> dict[str, list[str]]:
    """By each class of a scale, what its passage says is given no class: the definitions there
    that say something is not done. The classes of a scale are two definitions of one passage or
    more, besides that one, that one way of computing is ruled of, or that stand under the
    scale's own word (`scales`). That word, where the definition is of it (`itself`), is given each
    class its own sentences do not tell: of a scale of four whose last stands in the next sentence,
    a reading asked where that one begins (2026-12-29). (What a definition lists is none: a sum
    lists its parts as well.)"""
    of_passage: dict[int, list[DocumentStatement]] = defaultdict(list)
    for s in statements:
        if s.kind == "definition" and s.term.strip():
            of_passage[s.evidence.segment].append(s)
    computed = [b.on for b in bearings.bearings if b.role == "computes"]
    found: dict[str, list[str]] = defaultdict(list)
    for defined in of_passage.values():
        for aside in defined:
            if aside.shape is None or not aside.shape.negated:
                continue
            others = [s for s in defined if plain(s.term) != plain(aside.term)]
            for on in computed:
                classes = [s for s in others if s.id in on]
                if len({plain(s.term) for s in classes}) > 1:
                    for s in classes:
                        found[s.id].append(aside.id)
    for scale in scales(statements, headings):
        for s in scale.classes:
            found[s.id] += [x.id for x in scale.none if plain(x.term) != plain(s.term)]
        own = plain("\n".join(f"{s.text}\n{s.evidence.quote}" for s in scale.own))
        more = scale.classes if plain(scale.word) in itself else scale.none
        for s in scale.own:
            found[s.id] += [x.id for x in more if plain(x.evidence.quote) not in own]
    return found


# What a rule says that makes the number another whatever is asked of it: what is counted and
# what never is, what counts once, what a value nobody wrote down is taken for, and how it is
# made. The day or the group a row is in, and how a figure is shown, are a question's to have.
_CHANGES: frozenset[Role] = frozenset({"counts", "once", "missing", "computes"})


def changing(statements: Sequence[DocumentStatement], bearings: DocumentBearings) -> set[str]:
    """What the rules of a document say (Rule.says) that make a number another whatever is asked
    of it. One a reading leaves to the question all the same ("those open on that day") is none
    of what it computes, and is to be said beside it."""
    return _said_as(statements, bearings, _CHANGES)


def of_days(statements: Sequence[DocumentStatement], bearings: DocumentBearings) -> set[str]:
    """What those say that put a row in a period: the day it is of, a calendar, a time zone. The
    number is the same by them until a question names a period."""
    return _said_as(statements, bearings, frozenset({"date"}))


def of_steps(statements: Sequence[DocumentStatement], bearings: DocumentBearings) -> set[str]:
    """What those say that tell a step of the computing, whichever of the document's words they
    were placed on: the unit its amounts are kept in is of every one that reads them."""
    return _said_as(statements, bearings, frozenset({"computes"}))


def of_its_rows(
    statements: Sequence[DocumentStatement], bearings: DocumentBearings, words: Collection[str]
) -> set[str]:
    """What those say that are placed on a sentence defining one of `words`, and tell which rows
    are counted or which of those that repeat. One of everything the document defines is said of
    no figure: how a list of any is cut stands among them ("those level with the last are listed
    too")."""
    return {rule_of(s).says for s in _on_its_rows(statements, bearings, words)}


def _on_its_rows(
    statements: Sequence[DocumentStatement], bearings: DocumentBearings, words: Collection[str]
) -> list[DocumentStatement]:
    mine = {plain(w) for w in words}
    defining = {s.id for s in statements if s.term.strip() and plain(s.term) in mine}
    those = [b for b in bearings.bearings if b.role in ("counts", "once")]
    on_it = {b.statement for b in those if not b.every and not defining.isdisjoint(b.on)}
    return [s for s in statements if s.id in on_it]


def always_so(
    statements: Sequence[DocumentStatement], bearings: DocumentBearings, words: Collection[str]
) -> set[str]:
    """What those say that is so of one of `words` whatever is asked of it: the rules of its rows
    (`of_its_rows`) by which some are not counted, and every sentence that says what it is. Whoever
    asks names a day and a group, and is told of neither. "A stay called off has no grade" was left
    to them, and those were graded; so was how the number of several is made of each one's
    (2026-12-28). A rule that says which rows are counted, and of none that it is not, was so left
    in ten definitions of sixteen businesses, and the number was theirs all the same."""
    mine = {plain(w) for w in words}
    less = [
        s
        for s in _on_its_rows(statements, bearings, words)
        if s.shape is not None and s.shape.negated
    ]
    defining = [s for s in statements if s.kind not in BEARING and plain(s.term) in mine]
    return {rule_of(s).says for s in (*less, *defining)}


def _said_as(
    statements: Sequence[DocumentStatement], bearings: DocumentBearings, roles: Collection[Role]
) -> set[str]:
    those = {b.statement for b in bearings.bearings if b.role in roles}
    return {rule_of(s).says for s in statements if s.id in those}


def words_changed(statements: Sequence[DocumentStatement], bearings: DocumentBearings) -> set[str]:
    """The words (plain) that a document defines and whose own sentence is not all it says of
    what is counted: a rule bears on that very sentence, or on everything the document defines,
    and the number is another without it. "A long call: over 12 hours" is one condition, and a
    page on, a call that was called off counts for nothing."""
    of = {s.id: plain(s.term) for s in statements if s.term.strip()}
    changing = [b for b in bearings.bearings if b.role in _CHANGES]
    if any(b.every for b in changing):
        return {*of.values()}
    return {of[thing] for b in changing for thing in b.on if thing in of}


def limits_said(words: str) -> set[LimitSaid]:
    """The numbers words write, each with the first letter after it: "3 nights" and "a 3-night
    stay" are of one thing, "60분" and "60장" of two."""
    said = unicodedata.normalize("NFKC", words).casefold()
    return {(Decimal(m[1].replace(",", "")), m[2]) for m in _LIMIT.finditer(said)}


def rules_limiting(
    statements: Sequence[DocumentStatement], limits: Set[LimitSaid], said: Collection[str]
) -> list[Rule]:
    """The rules of a document that write one of `limits`, whatever they were placed on. A fact
    works an example by it, and is no rule of what is counted."""
    ruling = [s for s in statements if s.kind == "rule"]
    return _given(
        [s for s in ruling if limits & limits_said(f"{s.text}\n{s.evidence.quote}")], said
    )


def rules_of_rows(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings,
    read: Mapping[str, Collection[str]],
    tables: Collection[str],
    says: Callable[[str], Collection[str]],
    said: Collection[str],
) -> list[Rule]:
    """The rules of a document that say how rows of one of `tables` that repeat are counted:
    those that bear on two of the words it defines, or more, that were read of that table
    (`read`: by each word, plain, the tables it was read of), and that name none of what it
    defines (`says`: which of that a text says). One that bears on a single figure may be of
    that alone, and a word that holds another ("average wait") is no second one."""
    word = {s.id: plain(s.term) for s in statements if s.term.strip()}
    found = set()
    for b in bearings.bearings:
        if b.role != "once":
            continue
        on = {word[thing] for thing in b.on if thing in word}
        for table in tables:
            of = [w for w in on if table in read.get(w, ())]
            if len([w for w in of if not any(o != w and o in w for o in of)]) > 1:
                found.add(b.statement)
    of_rows = [s for s in statements if s.id in found]
    return _given([s for s in of_rows if not says(f"{s.text}\n{s.evidence.quote}")], said)


def rulings(statements: Sequence[DocumentStatement]) -> list[str]:
    """What each rule of a document says, with the words quoted of it: a document that defines
    no word of a figure may rule of it all the same (`rules_saying`)."""
    return [f"{s.text}\n{s.evidence.quote}" for s in statements if s.kind == "rule"]


def rules_saying(
    statements: Sequence[DocumentStatement],
    says: Callable[[str], Collection[str]],
    said: Collection[str],
    bearings: DocumentBearings | None = None,
    words: Collection[str] = (),
    states: Callable[[str], Collection[str]] = lambda _text: (),
) -> list[Rule]:
    """The rules of another document that say a word the definition is of or is built on
    (`says`: which of them a text says), whatever that document defines: they may change how
    it is computed. `words`: what the definition is of and what its own words say; one its
    document states of other words alone (`bearings`) says so (Rule.about). `states`: which of
    the words the document's own statements are of a text says."""
    saying = [
        s for s in statements if s.kind in BEARING and (says(s.text) or says(s.evidence.quote))
    ]
    of = _of_others(statements, bearings, words)
    mine = {plain(w) for w in words}

    def named(text: str) -> set[str]:
        return mine & {plain(w) for w in says(text)}

    def names_the_word(s: DocumentStatement) -> bool:
        """Whether what a rule is of are kinds of the word, and it says the word beside them, or
        goes on from a sentence that does."""
        kinds = of.get(s.id, [])
        every = [named(kind) for kind in kinds]
        if not all(every):
            return False
        whole = set().union(*every)

        def says_whose(text: str) -> bool:
            return bool(named(text) & whole) or bool(states(text))

        rest = _goes_on_from(s, statements, says_whose)
        for kind in sorted(kinds, key=len, reverse=True):
            rest = re.sub(re.escape(kind), " ", rest, flags=re.IGNORECASE)
        return bool(named(rest) & whole)

    return _given(saying, said, of, {s.id for s in saying if names_the_word(s)})


def _goes_on_from(
    s: DocumentStatement,
    statements: Sequence[DocumentStatement],
    says_whose: Callable[[str], bool],
) -> str:
    """The words that say what a rule is of: its own, or, where they say no word it could be of,
    those of the nearest sentence before it in its passage that do. "From May the takings are made
    another way. The nights on a cot are counted too." The second is of the takings as the first
    is, and no reader needs to be told so (2026-12-29)."""
    own = f"{s.text}\n{s.evidence.quote}"
    if says_whose(own):
        return own
    at = s.evidence
    before = [
        x for x in statements if x.evidence.segment == at.segment and x.evidence.start < at.start
    ]
    before.sort(key=lambda x: x.evidence.start, reverse=True)
    each = (f"{x.term}\n{x.text}\n{x.evidence.quote}" for x in before)
    return next((words for words in each if says_whose(words)), own)


def _of_others(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings | None,
    words: Collection[str],
) -> dict[str, list[str]]:
    """What each rule is of, by the word it defines itself and those of what it bears on (of a
    rule, what that one is of), where none of them is one of `words`. One of no word, and one
    of everything its document defines, may be of any."""
    mine, terms = {plain(w) for w in words}, {s.id: s.term.strip() for s in statements}
    on = {b.statement: b.on for b in bearings.bearings} if bearings is not None else {}
    found: dict[str, list[str]] = {}
    for s in statements:
        if s.kind not in BEARING:
            continue
        met = [s.id]
        for thing in met:  # what it finds is looked up in its turn
            met += [x for x in on.get(thing, ()) if x not in met]
        of = dict.fromkeys(term for x in met if (term := terms.get(x)))
        if of and not mine & {plain(term) for term in of}:
            found[s.id] = list(of)
    return found


def _given(
    statements: Sequence[DocumentStatement],
    said: Collection[str],
    about: Mapping[str, Sequence[str]] = MappingProxyType({}),
    kinds: Collection[str] = (),
) -> list[Rule]:
    """Statements as rules, one said twice once, those said by what is given already left.
    `about`: the words each is of, where the definition is of none of them; `kinds`: those of
    which these are kinds of its word."""
    whole = [plain(x) for x in said]
    given: dict[str, Rule] = {}
    for s in statements:
        text = plain(s.text)
        if text not in given and not any(text in x for x in whole):
            of = ", ".join(about.get(s.id, ()))
            given[text] = (
                rule_of(s)._replace(kinds=of)
                if s.id in kinds
                else rule_of(s)._replace(about=of, defines=bool(of and s.term.strip()))
            )
    return list(given.values())


def under_headings(
    rules: Sequence[Rule], statements: Sequence[DocumentStatement], headings: Mapping[int, str]
) -> list[Rule]:
    """The rules of a document with what they stand under in it (`headings`, by segment): one it
    says in several places, each of theirs. "Not counted in the figures of section 3" is no rule
    of what stands in section 5, and "in the table below" is of what stands with it
    (2026-12-29)."""
    under: dict[str, dict[str, None]] = defaultdict(dict)
    for s in statements:
        if title := headings.get(s.evidence.segment, "").strip():
            under[plain(s.text)][title] = None
    return [r._replace(at="; ".join(under.get(plain(r.says), ()))) for r in rules]


def in_their_paragraphs(
    rules: Sequence[Rule],
    statements: Sequence[DocumentStatement],
    before: Callable[[Sequence[DocumentStatement]], Mapping[str, str]],
) -> list[Rule]:
    """The rules of a document with what stands before the words quoted of each (`before`, by the
    id of a statement): which part of the document it is of may be said there, and no more by an
    analysis that tells the rule in words of its own ("never counted")."""
    said = {r.words() for r in rules}
    of: dict[str, DocumentStatement] = {}
    for s in statements:
        if (words := rule_of(s).words()) in said:
            of.setdefault(words, s)
    led = before([*of.values()])
    return [
        r._replace(before=led.get(s.id, "")) if (s := of.get(r.words())) is not None else r
        for r in rules
    ]


def rule_of(s: DocumentStatement) -> Rule:
    """A statement as it is given beside a definition."""
    quote = s.evidence.quote.strip()
    return Rule(s.text.strip(), "" if plain(quote) == plain(s.text) else quote)
