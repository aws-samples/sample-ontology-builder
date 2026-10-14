"""Versioned exact comparison of document proposals; never semantic similarity."""

import hashlib
import json
import re
import unicodedata
from typing import Any

NORMALIZATION = "document-review-1"
_SPACE = re.compile(r"[ \t]+")
_CODE = re.compile(r"(?:[{}\[\]]|^\s*(?:SELECT|WITH|INSERT|UPDATE|def |class |[\w.]+\s*:))", re.I)


def prose(value: str) -> str:
    """Collapse prose spacing while preserving literals, code and line structure.

    Multiline/structured text and unbalanced quoting stay exact. A changed code value,
    quoted space, negation, number, identifier or case never becomes an exact match.
    """
    text = value.strip()
    if (
        "\n" in text
        or "\r" in text
        or "`" in text
        or _CODE.search(text)
        or any(
            unicodedata.category(char) in {"Pi", "Pf"} or char in "「」『』〝〞〟＇＂ʼ′″"  # noqa: RUF001 — literal delimiters
            for char in text
        )
    ):
        return text
    pieces, plain = [], []
    index = 0
    while index < len(text):
        quote = text[index]
        if quote not in "'\"`":
            plain.append(quote)
            index += 1
            continue
        # A word-adjacent opener may be a possessive, contraction or literal prefix.
        # Guessing its pair can put real quoted code into the prose being collapsed.
        if quote == "'" and index > 0 and (text[index - 1].isalnum() or text[index - 1] == "_"):
            return text
        pieces.append(_SPACE.sub(" ", "".join(plain)))
        plain = []
        end = index + 1
        while end < len(text):
            if text[end] == "\\":
                end += 2
                continue
            if text[end] == quote:
                # A possessive inside a quote is not a reliable closing delimiter.
                if (
                    quote == "'"
                    and end + 1 < len(text)
                    and (text[end + 1].isalnum() or text[end + 1] == "_")
                ):
                    return text
                break
            end += 1
        if end >= len(text):
            return text
        pieces.append(text[index : end + 1])
        index = end + 1
    pieces.append(_SPACE.sub(" ", "".join(plain)))
    return "".join(pieces)


def word(value: str) -> str:
    # Terms are already case-insensitive in the knowledge editor and query resolver.
    return value.strip().casefold()


def definition(kind: str, value: dict[str, Any]) -> dict[str, Any]:
    """Only fields known to be prose or sets are normalized. Unknown fields stay."""
    result = dict(value)
    if kind == "term":
        result["term"] = word(str(value["term"]))
        result["meaning"] = prose(str(value["meaning"]))
    else:
        for field in ("label", "description"):
            if field in result:
                result[field] = prose(str(result[field]))
        if "synonyms" in result:
            result["synonyms"] = sorted(set(result["synonyms"]))
    return result


def fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def alternative_key(kind: str, value: dict[str, Any]) -> str:
    return fingerprint([NORMALIZATION, kind, definition(kind, value)])


def source_family(sha256: str) -> str:
    """A shared byte hash is a known original family, not independent corroboration."""
    return f"sha256:{sha256}" if re.fullmatch(r"[a-fA-F0-9]{64}", sha256) else ""
