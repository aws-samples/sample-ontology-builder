"""The things a document defines that a question may be of, by the words they share.

A question says "how many loans came back in time by branch" where a handbook defines "On-time
percentage": it says no name the document gives, and a handbook too long to give whole
(core.documents.given_rules) said nothing to it. Each thing defined is put among the others by
what is written of it: its name, its words in every language they were prepared in
(core.documents.texts), and the rules that bear on it (core.documents.bearings), against the
question's own words (BM25, as the question's tables are found: core.query.linking). A guess of
where to look and nothing more: what is found is given as the document's words, beside the
rest a question is given, and defines no word the question says.
"""

import re
from collections import defaultdict
from collections.abc import Sequence

from core.documents.kept_evidence import Sheet
from core.query.linking import Bm25, tokens

# The most things a question is given for the words it shares with them, and how near the
# nearest one another has to come. Of 442 things 277 questions needed and did not name, among
# the 18 to 52 each database defines, 6 at half as near held 51%, 12 at a third 63%.
MOST = 12
NEAR = 0.35
# Scripts that write words together: read in pairs of letters, as Hangul is (linking.tokens).
_TOGETHER = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+")
_LATIN = re.compile(r"[^\W\d_]+")
# A longer word is met by its beginning too ("returned", "returning").
_BEGINNING = 6


def words_of(text: str) -> list[str]:
    """The tokens a text is met by, in any script."""
    lowered = text.casefold()
    found = tokens(lowered)
    for run in _TOGETHER.findall(lowered):
        found += [run] if len(run) == 1 else [run[i : i + 2] for i in range(len(run) - 1)]
    for word in _LATIN.findall(lowered):
        if not word.isascii():
            continue
        if len(word) > 3 and word.endswith("s"):
            found.append(word[:-1])
        if len(word) > _BEGINNING:
            found.append(word[:_BEGINNING])
    return found


def meant(asked: Sequence[str], sheets: Sequence[Sheet]) -> dict[str, tuple[int, ...]]:
    """By document, the places of the statements defining what each text of `asked` may be of:
    the first text's before the next's, the nearest first, at most MOST of all `sheets` for
    each text, none less than NEAR as near as its first."""
    written: dict[tuple[int, int], list[str]] = {}
    for n, sheet in enumerate(sheets):
        bearing: dict[int, list[int]] = defaultdict(list)
        for of, rule in sheet.bears:
            bearing[of].append(rule)
        for i, said in enumerate(sheet.said):
            if said.kind == "fact" or not said.term.strip():
                continue
            texts = [said.term, said.term, said.text, said.texts]
            written[n, i] = words_of("\n".join([*texts, *(sheet.said[j].text for j in bearing[i])]))
    if not written:
        return {}
    keys = list(written)
    index = Bm25({str(at): written[key] for at, key in enumerate(keys)})
    found: dict[str, dict[int, None]] = {}
    for text in asked:
        ranked = [(keys[int(at)], score) for at, score in index.ranked(set(words_of(text)))]
        for (n, i), score in ranked[:MOST]:
            if score > 0 and score >= NEAR * ranked[0][1]:
                found.setdefault(sheets[n].document_id, {})[i] = None
    return {document: tuple(places) for document, places in found.items()}
