"""App-name restrictions using Unicode Scripts and UTS #39 confusable skeletons.

Data: unicode.org/Public/17.0.0/ucd/Scripts.txt and Public/18.0.0/security/confusables.txt.
Redistribution license accompanies the pinned data in unicode_data/LICENSE.txt.
"""

import bisect
import hashlib
import itertools
import json
import unicodedata
from functools import cache
from pathlib import Path
from typing import Any


class ReservedName(ValueError):
    pass


@cache
def _data() -> tuple[list[int], list[list[Any]], dict[str, str]]:
    folder = Path(__file__).parent / "unicode_data"
    content = (folder / "security.json").read_bytes()
    manifest = json.loads((folder / "manifest.json").read_text())
    if hashlib.sha256(content).hexdigest() != manifest["output_sha256"]:
        raise RuntimeError("Unicode name policy checksum mismatch.")
    value = json.loads(content)
    return [row[0] for row in value["scripts"]], value["scripts"], value["confusables"]


def _skeleton(name: str, *, q_tails: bool = True) -> str:
    _, _, mapping = _data()
    if q_tails:
        # These Q variants lose their tail under NFD or are not covered by UTS #39.
        name = unicodedata.normalize("NFC", name).translate(
            str.maketrans("ǪǫǬǭꝖꝗɊɋꝘꝙ℺Ꝍꝍ", "QqQqQqQqQqQQq")
        )
    else:
        # Strip marks before the Q tailoring, so e.g. Knǫria still compares as Knoria.
        name = "".join(
            ch
            for ch in unicodedata.normalize("NFD", name)
            if not unicodedata.category(ch).startswith("M")
        ).translate(str.maketrans("Ꝍꝍ", "Oo"))
    normalized = unicodedata.normalize("NFD", name)
    mapped = "".join(mapping.get(ch, ch) for ch in normalized)
    chars = list(unicodedata.normalize("NFD", mapped))
    # A below mark can turn O into a visual Q. Tailor only that cluster; ordinary O stays O.
    for index, ch in enumerate(chars):
        if not q_tails or ch not in {"O", "o"}:
            continue
        for mark in chars[index + 1 :]:
            if not unicodedata.combining(mark):
                break
            if unicodedata.combining(mark) in {200, 202, 204, 218, 220, 222, 233, 240}:
                chars[index] = "Q" if ch == "O" else "q"
                break
    return "".join(ch for ch in "".join(chars).casefold() if ch.isalnum())


def _matches(forms: tuple[str, str], brand: str, *, exact: bool = False) -> bool:
    tailored, plain = forms
    if any(value == brand if exact else brand in value for value in forms):
        return True
    if len(tailored) != len(plain) or (exact and len(tailored) != len(brand)):
        return False
    # Compare aligned alternatives without enumerating 2**N spellings. A mark on both
    # Amazon's o and Quick's Q must not make either whole-string form miss the brand.
    return any(
        all(ch in {tailored[start + index], plain[start + index]} for index, ch in enumerate(brand))
        for start in range(len(tailored) - len(brand) + 1)
    )


@cache
def _reserved() -> tuple[set[str], set[str]]:
    """The reserved brands' skeletons: contained anywhere, and whole names (the deny-list
    is the deployment's: application.settings.ReservedAppNames)."""
    from application.settings import reserved_app_names

    reserved = reserved_app_names()
    brands = list(reserved.names)
    exact = list(reserved.words)

    def variants(words: list[str]) -> set[str]:
        found: set[str] = set()
        for word in words:
            cases = [(c.lower(), c.upper()) if c.isascii() and c.isalpha() else (c,) for c in word]
            found.update(_skeleton("".join(chars)) for chars in itertools.product(*cases))
        return found

    return variants(brands), variants(exact)


def _small_capitals(name: str) -> str:
    result = []
    for ch in name:
        label = unicodedata.name(ch, "")
        suffix = label.removeprefix("LATIN LETTER SMALL CAPITAL ")
        result.append(
            suffix
            if label.startswith("LATIN LETTER SMALL CAPITAL ")
            and len(suffix) == 1
            and suffix.isascii()
            else ch
        )
    return "".join(result)


@cache
def _invisible_ranges() -> list[list[int]]:
    _data()  # Verify the packaged checksum before reading any policy section.
    return [
        [int(start), int(end)]
        for start, end in json.loads(
            (Path(__file__).parent / "unicode_data/security.json").read_text()
        )["ignorable"]
    ]


def validate_name(name: str, *, first_party: bool = False) -> None:
    if (
        not name.strip()
        or any(unicodedata.category(ch).startswith("C") for ch in name)
        or any(
            ch == "\u2800" or any(start <= ord(ch) <= end for start, end in _invisible_ranges())
            for ch in name
        )
    ):
        raise ValueError("App names cannot contain control or formatting characters.")
    starts, ranges, _ = _data()
    scripts = set()
    for ch in unicodedata.normalize("NFKC", name):
        index = bisect.bisect_right(starts, ord(ch)) - 1
        script = ranges[index][2] if index >= 0 and ord(ch) <= ranges[index][1] else "Unknown"
        if script not in {"Common", "Inherited"}:
            scripts.add(script)
    # Native Japanese and Korean orthographies legitimately combine these scripts.
    if len(scripts) > 1 and not (
        scripts <= {"Han", "Hiragana", "Katakana"} or scripts <= {"Han", "Hangul"}
    ):
        raise ValueError("App names cannot mix unrelated writing systems.")
    reserved, exact = _reserved()
    skeletons = {
        (_skeleton(value), _skeleton(value, q_tails=False))
        for value in (name, _small_capitals(name), unicodedata.normalize("NFKC", name))
    }
    if not first_party and any(
        any(_matches(forms, brand) for brand in reserved)
        or any(_matches(forms, brand, exact=True) for brand in exact)
        for forms in skeletons
    ):
        raise ReservedName("This app name is reserved for a pre-registered client.")
