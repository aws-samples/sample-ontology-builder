"""A formula as a document writes it, kept as written and read by code: the words after a
definition's word and "=" on its line (`written_formula`), and their arithmetic read
deterministically (`parse`), its grouping kept, into a tree of + - * / over numbers and
the names it is written of. A name is a column or another definition's word, bound where
the formula is used (core.query.document_held), never here.

Never the reading model's words for it: "Spread Percentage divided by volmeter times 0.1"
was the analysis's sentence of `\\frac{Spread Percentage}{volmeter \\times 0.1}`, and the SQL
written from the sentence divided by volmeter and multiplied by 0.1, a hundredth of the
document's figure (2026-12-08 audit, crypto's Volatility-Adjusted Spread).

What it reads (LaTeX or plain text): numbers (a power of a number written out: 10^3,
10^{-2}), names (\\text{X}, an escaped \\_, words and spaces between operators), + - and a
leading minus, * \\times \\cdot and the multiplication signs, / and the division sign,
\\frac{a}{b}, grouping by ( ) [ ] { } and \\left( \\right), a name or a group raised to -1
(1/x), 2 or 3 (x·x, x·x·x), a root written \\sqrt{...} or x^{0.5}, and "\\times 100\\%" as
the number of percent it says. Other syntax is unread, including indexed roots, exponentials,
absolute values, cases and comparisons. A phrase between operators ("a or b") reads
as one name. The reader also refuses any other percent ("\\times 10\\%" is a
tenth to one reader and ten to another), a name before a group ("COUNT(x)" is a function,
"Spread Percentage (SP)" an aside: neither is a product), a comma inside a number other
than a thousand's (1,000 is read as the languages a project is read in write it; "0,5" is
a half, or 0 and 5): the words are still the formula as written, never read otherwise.
"""

import ast
import math
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

Op = Literal["+", "-", "*", "/"]

# The most nodes a formula is read into; past it, none (Expression's own bound is larger).
MOST_NODES = 64
# The most tokens and groups inside one another a line is read through, before reading it:
# a document's line is no input to descend into without a bound (a formula of MOST_NODES
# is far inside both).
MOST_TOKENS = 4 * MOST_NODES
MOST_DEPTH = 16


@dataclass(frozen=True)
class Node:
    """One node of a formula: a number, a name, a square root or two nodes joined by `op`."""

    op: Op | None = None
    left: Node | None = None
    right: Node | None = None
    number: float | None = None
    name: str | None = None
    sqrt: Node | None = None

    def names(self) -> list[str]:
        """The names it is written of, in order, each once."""
        if self.name is not None:
            return [self.name]
        found: list[str] = []
        for side in (self.left, self.right, self.sqrt):
            for n in side.names() if side is not None else ():
                if n not in found:
                    found.append(n)
        return found

    def size(self) -> int:
        return 1 + sum(s.size() for s in (self.left, self.right, self.sqrt) if s is not None)


def grouped(node: Node) -> str:
    """The tree written with each group in brackets: what it computes first is said, never
    left to a reader ("[Spread Percentage] / (volmeter * 0.1)"). A name of more than one
    word in square brackets: one name as written ("[bidunits or askunits]"). A number with
    every digit it is written with (1.609344, never the six of `g`: 1.60934)."""
    if node.sqrt is not None:
        return f"sqrt({grouped(node.sqrt)})"
    if node.number is not None:
        return f"{node.number:.15g}"
    if node.name is not None:
        return f"[{node.name}]" if len(node.name.split()) > 1 else node.name
    assert node.left is not None and node.right is not None
    left, right = (
        grouped(s) if s.op is None else f"({grouped(s)})" for s in (node.left, node.right)
    )
    return f"{left} {node.op} {right}"


def evaluate(node: Node, values: dict[str, float]) -> float | None:
    """Its value for each name's; None where it divides by 0 (a row of no value)."""
    if node.sqrt is not None:
        x = evaluate(node.sqrt, values)
        return math.sqrt(x) if x is not None and x >= 0 else None
    if node.number is not None:
        return node.number
    if node.name is not None:
        return values[node.name]
    assert node.left is not None and node.right is not None
    a, b = evaluate(node.left, values), evaluate(node.right, values)
    if a is None or b is None:
        return None
    if node.op == "+":
        return a + b
    if node.op == "-":
        return a - b
    if node.op == "*":
        return a * b
    return None if b == 0 else a / b


# ======================================================================================
# Finding it: the words after the definition's word and "=" on its line
# ======================================================================================

# A clause the document writes after the formula, of its words ("where X is ..."): not the
# formula's arithmetic, kept as written beside it.
_WHERE = re.compile(r",?\s*(?:\\text\{\s*)?(?:where|wobei|où|여기서|단,)\b", re.IGNORECASE)
_ABBREVIATION = re.compile(r"\s+\(([A-Z][A-Z0-9_]{1,15})\)$")
# The start of a written equation: its own line, a field's value, or a math delimiter.
_EQUATION_START = r"(?:^|[:\uff1a]|\${1,2}|\\\[|\\\()[ \t]*"


_MATH = {r"\[": r"\]", r"\(": r"\)"}


def _equation(text: str, start: int, line: str) -> str:
    """Retain a math opener that belongs to the equation, not to the title."""
    prefix = text[:start].rstrip(" \t")[-2:]
    return prefix + line if prefix in _MATH else line


def _math_content(text: str) -> str:
    """Remove one terminal stop and a matching pair of outer math delimiters."""
    value = text.strip()
    stop = value.endswith((".", "。"))
    if stop:
        value = value[:-1].rstrip()
    end = _MATH.get(value[:2])
    if end:
        if not value.endswith(end):
            return ""
        value = value[2:-2].strip()
        if not stop and value.endswith((".", "。")):
            value = value[:-1].rstrip()
    return "" if value.endswith((".", "。")) else value


def another_says(formula: str, word: str, text: str) -> bool:
    """Whether the name a formula is written by is another word's in the text too: beside
    "Stock ratio (SR)", "Service reach (SR)"."""
    name = re.sub(
        r"^\\\w+\{(.*)\}$", r"\1", _math_content(formula).partition("=")[0].strip()
    ).strip()
    own = " ".join(word.partition("(")[0].split()).casefold()
    for at in re.finditer(rf"\([ \t]*{re.escape(name)}[ \t]*\)", text, re.IGNORECASE):
        line = text[: at.start()].rpartition("\n")[2]
        if not " ".join(re.sub(r"[*_`]", "", line).split()).casefold().endswith(own):
            return True
    return False


def titled_formula(title: str, text: str) -> str | None:
    """The one formula of a text whose whole left side is `title`; None of none or several."""
    literal = re.escape(title.strip())
    wrapped = rf"\\(?:text|mathrm|textit|textbf|operatorname)\{{[ \t]*{literal}[ \t]*\}}"
    pattern = (
        rf"(?:^[ \t]*|\$|\\\[|\\\()[ \t]*((?:{wrapped}|{literal})[ \t]*=(?!=)[ \t]*(\S[^\r\n]*))"
    )
    found: dict[str, str] = {}
    for match in re.finditer(pattern, text, re.IGNORECASE | re.MULTILINE):
        found.setdefault(match[2].strip(), _equation(text, match.start(1), match[1].strip()))
    return next(iter(found.values())) if len(found) == 1 else None


def written_formula(forms: list[str], text: str) -> str | None:
    """The formula a text writes for a word said by any of `forms` ("Volatility-Adjusted
    Spread = \\frac{...}{...}, \\text{where ...}"): the rest of the line after the word and
    "=", as written, its clause of words too; None where no line writes one, or where they
    write several that differ: which is the word's, the text alone does not say. The word is
    matched whole (no letter or digit beside it), its case aside."""
    names = sorted({f.strip() for f in forms if f.strip()}, key=lambda f: (-len(f), f))
    equations: dict[str, str] = {}
    for form in names:
        pattern = rf"(?<![\w\\-]){re.escape(form)}[ \t]*=(?!=)[ \t]*([^\r\n]+)"
        for match in re.finditer(pattern, text, re.IGNORECASE):
            rhs = match[1].strip()
            if rhs:
                equations.setdefault(rhs, _equation(text, match.start(), f"{form} = {rhs}"))
    abbreviations: set[str] = set()
    for form in names:
        # A short name printed in the definition's title, e.g. "Mass-flow ratio (MFR)".
        alias = _ABBREVIATION.search(form.strip())
        if alias:
            # A unit or reference system in parentheses is not necessarily a second
            # name. When it wasn't independently supplied as a synonym, the letters
            # must also agree with the title ("Response time (MS)" is not named MS).
            parts = re.findall(r"[^\W_]+", form[: alias.start()], flags=re.UNICODE)
            initials = "".join(part[0] for part in parts)
            if initials.casefold() == alias[1].casefold():
                abbreviations.add(alias[1])
    for form in sorted(set(names) | abbreviations, key=lambda f: (-len(f), f)):
        literal = re.escape(form)
        # A typesetting command is part of the written left-hand side. Keep the matched
        # spelling and the right-hand side from the same line, including any qualifier.
        wrapped = rf"\\(?:text|mathrm|textit|textbf|operatorname)\{{[ \t]*{literal}[ \t]*\}}"
        lhs = rf"(?:{wrapped}|{literal})" if form in abbreviations else wrapped
        pattern = rf"{_EQUATION_START}({lhs}[ \t]*=(?!=)[ \t]*(\S[^\r\n]*))"
        for match in re.finditer(pattern, text, re.IGNORECASE | re.MULTILINE):
            rhs = match[2].strip()
            equations.setdefault(rhs, _equation(text, match.start(1), match[1].strip()))
    return next(iter(equations.values())) if len(equations) == 1 else None


def arithmetic_of(formula: str) -> list[str]:
    """The arithmetic a formula as written says (`written_formula`'s): the words after
    "word =", the clause of words after it left out, each side of a further "=" on its
    own ("\\frac{A}{B} = debincratio": the ratio, and the column it is held in)."""
    text = formula.strip()
    if text[:2] in _MATH:
        text = _math_content(_before_comma(text))
    _, _, rest = text.partition("=")
    where = _WHERE.search(rest)
    said = rest[: where.start()] if where else rest
    value = _math_content(_before_comma(said))
    sides = [s.strip() for s in value.split("=")]
    return sides if all(sides) else []


# Words a document sets in bold or italics ("the total of **sales_amt**"): their marks are
# no operation. A power ("a**2") opens beside what it raises.
_SET_OFF = re.compile(
    r"(?<![\w)\]}*])(?:\*\*(\S(?:.*?\S)?)\*\*|\*([^\s*](?:[^*]*[^\s*])?)\*(?![\w(\[{*]))"
)
# A stroke or a middle dot standing apart, or beside a number or a group, is an operation;
# between two words it may only set them side by side ("inbound\u00b7outbound quantity").
_APART = r"(?<=\s){0}(?=\s)|(?<=[\d)\]}}]){0}|{0}(?=[\d(\[{{\\])"
_DIVIDES = re.compile(r"\\[dt]?frac|\\div|\u00f7|" + _APART.format("/"))
_MULTIPLIES = re.compile(
    r"\\times|\\cdot|[*\u00d7\u2219\u22c5]|" + _APART.format("\u00b7"),
)
# Words a stroke sets side by side at the head of one phrase ("card/cash payments received").
_SIDE_BY_SIDE = re.compile(r"(?P<words>[^\s/]+(?:/[^\s/]+)+)(?P<phrase>(?:\s+[^\s/]+)+)")
_BETWEEN_NAMES = re.compile(
    r"\\[A-Za-z]+|[*/=(){}\[\]|+\u00d7\u00f7\u00b7\u2219\u22c5]|(?<=\s)[-\u2212\u2013](?=\s)"
)


@dataclass(frozen=True)
class Side:
    """What one side of a formula is made of (arithmetic_of), by its marks alone, whatever
    script its names are in: the reader below reads Latin letters."""

    divides: bool
    multiplies: bool
    # The names between its operations and groups; of words set side by side, those before
    # the last, which the phrase runs on from.
    names: list[str]
    # Whether a stroke sets words side by side at the head of a phrase: "card/cash payments"
    # lists them, "sales/all customers" divides, and nothing in how it is written says which.
    listed: bool


def side_of(written: str) -> Side:
    """A side of a formula as written, read for what it is made of (Side)."""
    text = _SET_OFF.sub(lambda m: m[1] or m[2], written)
    divides = _DIVIDES.search(text) is not None
    multiplies = _MULTIPLIES.search(text) is not None
    if not divides and "/" in text:
        beside = None if multiplies else _SIDE_BY_SIDE.fullmatch(text.strip())
        words = beside["words"].split("/") if beside else []
        if beside and beside["phrase"].split()[-1] not in words:
            return Side(divides=False, multiplies=False, names=words[:-1], listed=True)
        divides = True
    names = [" ".join(n.split()) for n in _BETWEEN_NAMES.split(text)]
    return Side(
        divides=divides,
        multiplies=multiplies,
        names=[n for n in names if n and not _NUMBER.fullmatch(n)],
        listed=False,
    )


def _before_comma(text: str) -> str:
    """The words before the first comma outside any group: what follows is said of it
    ("custlifeval, which factors in ..."), never its arithmetic. A comma between digits is
    of a number (a thousand's, or no number read: _thousands), never a clause's: cut there,
    "a \\times 1,000" would be read as a times 1."""
    depth = 0
    for i, c in enumerate(text):
        if c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
        elif c == "," and depth == 0 and not (text[i - 1 : i] + text[i + 1 : i + 2]).isdigit():
            return text[:i]
    return text


# A comma between a digit and three more (and no further digit) groups a number's thousands
# (1,000 and LaTeX's 1{,}000), as the languages a project is read in write it. Any other
# comma between digits is left, for the reader to read as no number ("0,5": a half or 0
# and 5).
_THOUSANDS = re.compile(r"(?<=\d)(?:,|\{,\})(?=\d{3}(?!\d))")


def _thousands(text: str) -> str:
    return _THOUSANDS.sub("", text)


# A number written on its own (not of a name: rsi14spot, ipcountrynum).
_OWN_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def numbers_of(text: str) -> set[float]:
    """The numbers a text writes on their own, a thousand's comma read as written."""
    return {float(n) for n in _OWN_NUMBER.findall(_thousands(text))}


# ======================================================================================
# Reading it: a tokenizer and a recursive descent over + - * / and groups
# ======================================================================================


class Unread(ValueError):
    """Words the formula reader does not read as arithmetic."""


class OutsideDomain(ArithmeticError):
    """A row on which the explicitly requested arithmetic has no defined result."""


_TIMES = ("\\times", "\\cdot", "\u00d7", "\u00b7", "\u2219", "\u22c5", "*")
_DIVIDE = ("÷", "/")
_OPENS = {"(": ")", "[": "]", "{": "}"}


# A backslash read as a control character where the text passed through an unescaped JSON
# string ("\\text" as a tab and "ext"): the letter it stood before, written back.
_CONTROLS = {"\t": "\\t", "\f": "\\f", "\b": "\\b", "\r": "\\r", "\v": "\\v"}


def _normalized(text: str) -> str:
    out = re.sub(r"[\t\f\b\r\v](?=[a-z])", lambda m: _CONTROLS[m.group()], text)
    out = _thousands(out.replace("$", " "))
    # A name's subscript is of the name: SSE_{avg} is SSE_avg.
    out = re.sub(
        r"([A-Za-z0-9])_\{([A-Za-z0-9_ ]*)\}",
        lambda m: m.group(1) + "_" + m.group(2).replace(" ", "_"),
        out,
    )
    for left, right in (("\\left", ""), ("\\right", ""), ("\\,", " "), ("\\;", " "), ("\\!", "")):
        out = out.replace(left, right)
    out = out.replace("\\_", "_")
    # "\times 100\%": the figure as a number of percent (times 100). Any other percent is
    # left, read as no formula (the module's doc).
    out = re.sub(r"(?<![\d.])100\s*\\?%", "100", out)
    out = out.replace("\u2212", "-").replace("\u2013", "-")  # minus sign, en dash
    for t in _TIMES:
        out = out.replace(t, " * ")
    out = out.replace("÷", " / ")
    # \text{X}, \mathrm{X}, \textit{X}: the name X.
    out = re.sub(r"\\(?:text|mathrm|textit|textbf|operatorname)\s*\{([^{}]*)\}", r" \1 ", out)
    return " ".join(out.split())


_NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*(?:\s+[A-Za-z_][A-Za-z0-9_.\-]*)*")


def _tokens(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith(("\\frac", "\\sqrt"), i):
            tokens.append(text[i : i + 5])
            i += 5
        elif c == "\\":
            raise Unread(text[i : i + 12])
        elif c in "+-*/^" or c in _OPENS or c in _OPENS.values():
            tokens.append(c)
            i += 1
        elif (m := _NUMBER.match(text, i)) is not None:
            tokens.append(m.group())
            i = m.end()
        elif (m := _NAME.match(text, i)) is not None:
            name = m.group().rstrip(".-")
            tokens.append("name:" + name)
            i += len(name)
        else:
            raise Unread(text[i : i + 12])
    return tokens


class _Reader:
    def __init__(self, tokens: list[str]):
        self.tokens, self.at = tokens, 0

    def peek(self) -> str | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self, expected: str | None = None) -> str:
        found = self.peek()
        if found is None or (expected is not None and found != expected):
            raise Unread(f"expected {expected}, found {found}")
        self.at += 1
        return found

    def sum(self) -> Node:
        node = self.product()
        while self.peek() in ("+", "-"):
            op = self.take()
            node = Node(op=op, left=node, right=self.product())  # type: ignore[arg-type]
        return node

    def product(self) -> Node:
        node = self.unary()
        while True:
            found = self.peek()
            if found in ("*", "/"):
                self.take()
                node = Node(op=found, left=node, right=self.unary())  # type: ignore[arg-type]
            elif found is not None and (found in _OPENS or found in ("\\frac", "\\sqrt")):
                # Written side by side ("2(a+b)", "x \frac{a}{b}"): a product.
                node = Node(op="*", left=node, right=self.unary())
            else:
                return node

    def unary(self) -> Node:
        if self.peek() == "-":
            self.take()
            return Node(op="*", left=Node(number=-1.0), right=self.unary())
        if self.peek() == "+":
            self.take()
        return self.power()

    def power(self) -> Node:
        base = self.atom()
        if self.peek() != "^":
            return base
        self.take()
        exponent = self.exponent()
        if base.number is not None:
            try:
                value = base.number**exponent
            except (OverflowError, ZeroDivisionError) as error:
                raise Unread("power") from error
            if not isinstance(value, float | int) or not math.isfinite(value):
                raise Unread("power")
            return Node(number=float(value))
        if exponent == 0.5:
            return Node(sqrt=base)
        if exponent == -1:
            return Node(op="/", left=Node(number=1.0), right=base)
        if exponent in (2, 3):
            node = base
            for _ in range(int(exponent) - 1):
                node = Node(op="*", left=node, right=base)
            return node
        raise Unread(f"power {exponent}")

    def exponent(self) -> float:
        if self.peek() == "{":
            self.take("{")
            sign = -1.0 if self.peek() == "-" else 1.0
            if sign < 0:
                self.take()
            found = self.take()
            self.take("}")
        else:
            sign = 1.0
            if self.peek() == "-":
                self.take()
                sign = -1.0
            found = self.take()
        if not _NUMBER.fullmatch(found):
            raise Unread("exponent")
        if float(found) == 0.5 and not re.fullmatch(r"0*\.50*", found):
            raise Unread("inexact half power")
        return sign * float(found)

    def atom(self) -> Node:
        found = self.take()
        if found == "\\sqrt":
            return Node(sqrt=self.group("{"))
        if found == "\\frac":
            top = self.group("{")
            bottom = self.group("{")
            return Node(op="/", left=top, right=bottom)
        if found in _OPENS:
            inner = self.sum()
            self.take(_OPENS[found])
            return inner
        if found.startswith("name:"):
            if self.peek() in _OPENS:
                # A name before a group is a function's ("COUNT(txregistry)") or an aside
                # ("Spread Percentage (SP)"), never a product of the two.
                raise Unread(found)
            return Node(name=found[5:])
        if _NUMBER.fullmatch(found):
            return Node(number=float(found))
        raise Unread(found)

    def group(self, opening: str) -> Node:
        self.take(opening)
        inner = self.sum()
        self.take(_OPENS[opening])
        return inner


def _depth(tokens: list[str]) -> int:
    """The most groups the tokens open inside one another."""
    depth = most = 0
    for t in tokens:
        if t in _OPENS:
            depth += 1
            most = max(most, depth)
        elif t in _OPENS.values():
            depth -= 1
    return most


def parse(arithmetic: str) -> Node | None:
    """The tree of the arithmetic as written (one side of `arithmetic_of`), its grouping
    kept; None where it says anything the reader does not read (module doc)."""
    try:
        tokens = _tokens(_normalized(arithmetic))
        if len(tokens) > MOST_TOKENS or _depth(tokens) > MOST_DEPTH:
            return None
        reader = _Reader(tokens)
        node = reader.sum()
        if reader.peek() is not None:
            raise Unread(str(reader.peek()))
    except Unread:
        return None
    return node if node.size() <= MOST_NODES else None


def read_formula(formula: str) -> list[Node]:
    """Each side of a formula's arithmetic the reader reads (`arithmetic_of`, `parse`)."""
    return [n for side in arithmetic_of(formula) if (n := parse(side)) is not None]


# ======================================================================================
# Its value checked a second way: the arithmetic as Python reads it
# ======================================================================================


def _as_python(arithmetic: str, names: list[str]) -> str:
    """The arithmetic written as a Python expression, independently of the tree: each
    name a variable, \\frac{a}{b} as ((a)/(b)) (innermost first), ^ as **."""
    out = _normalized(arithmetic)
    for i, name in enumerate(sorted(names, key=len, reverse=True)):
        out = re.sub(r"(?<![\w.])" + re.escape(name) + r"(?![\w])", f" v{i} ", out)
    # A fraction written beside what is before it is a product ("x \\frac{a}{b}"), as the
    # reader reads it: a fraction is no function's call.
    out = re.sub(r"(v\d+|\d|[)}\]])\s*(\\(?:frac|sqrt))", r"\1*\2", out)
    while "\\frac" in out or "\\sqrt" in out:
        replaced = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"((\1)/(\2))", out)
        replaced = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", replaced)
        if replaced == out:
            raise Unread("unmatched formula group")
        out = replaced
    out = out.replace("{", "(").replace("}", ")").replace("[", "(").replace("]", ")")
    out = out.replace("^", "**")
    # Side by side is a product: ")(" and "2(" and ")v0"; never a variable and a group
    # ("v0 (": a call, as Python reads it, as the reader reads a name before a group).
    out = re.sub(r"\)\s*\(", ")*(", out)
    out = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*\(", r"\1*(", out)
    out = re.sub(r"\)\s*(v\d+|\d)", r")*\1", out)
    return out.strip()


# The arithmetic Python's grammar reads (`_as_python`), its value computed in floats over
# its tree: numbers, the variables, + - * / ** and a sign, nothing else. Never eval: a
# document's line is no code to run, and an int power no number to build ("10^{300}
# \times 10^{300}", exact, is past any float).
_BINARY: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: math.pow,
}


def _python_value(node: ast.expr, variables: dict[str, float]) -> float:
    value = node.value if isinstance(node, ast.Constant) else None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(node, ast.Name) and node.id in variables:
        return variables[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        value = _python_value(node.operand, variables)
        return -value if isinstance(node.op, ast.USub) else value
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "sqrt"
        and len(node.args) == 1
        and not node.keywords
    ):
        value = _python_value(node.args[0], variables)
        if value < 0:
            raise OutsideDomain
        return math.sqrt(value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = (_python_value(n, variables) for n in (node.left, node.right))
        return _BINARY[type(node.op)](left, right)
    raise Unread(type(node).__name__)


def agrees(arithmetic: str, node: Node, samples: int = 5) -> bool:
    """Whether the tree's value is the arithmetic's as Python reads it, for each of a few
    sets of small values of its names (none of them 0): a tree that lost a group, or
    moved one, differs. Fixed values: the same answer every time."""
    ordered = sorted(node.names(), key=len, reverse=True)
    try:
        python = ast.parse(_as_python(arithmetic, ordered), mode="eval").body
    except Unread, SyntaxError, ValueError:
        return False
    for k in range(samples):
        values = {name: 1.5 + ((i * 7 + k * 3) % 11) * 0.75 for i, name in enumerate(ordered)}
        variables = {f"v{i}": values[name] for i, name in enumerate(ordered)}
        expected: float | None
        try:
            expected = _python_value(python, variables)
        except ZeroDivisionError, OutsideDomain:
            expected = None
        except Unread, ArithmeticError, ValueError:
            # Not arithmetic to Python (a call), or past a float (math.pow's overflow, or
            # its domain): no value to agree with.
            return False
        got = evaluate(node, values)
        if expected is None or got is None:
            if expected is not got:
                return False
            continue
        if not math.isclose(got, expected, rel_tol=1e-9, abs_tol=1e-12):
            return False
    return True


def checked(formula: str) -> tuple[Node | None, str]:
    """The tree of a formula's arithmetic (its first side: `arithmetic_of`), read (`parse`)
    and its value checked a second way (`agrees`), or why none: "unread", "value_differs".
    The one reading of a formula both its order said (formula_said) and its execution
    (core.query.document_held) are of."""
    sides = arithmetic_of(formula)
    node = parse(sides[0]) if sides else None
    if node is None:
        return None, "unread"
    if not agrees(sides[0], node):
        return None, "value_differs"
    return node, ""


# ======================================================================================
# What a reading is given of it
# ======================================================================================

# The most characters of a formula as written a reading is given.
MOST_SAID = 600
_ORDER = " (계산 순서, 괄호대로: {order})"


def formula_said(formula: str) -> str:
    """A formula as written (written_formula's line), for a reading of a question: the line
    and, read by code and checked on its values (agrees), the order of its computation in
    brackets (grouped), so a group is never lost to words ("divided by volmeter times
    0.1": 2026-12-08 audit, a hundredth of the document's figure). "" for none."""
    if not formula:
        return ""
    said = formula[:MOST_SAID]
    node, _ = checked(formula)
    if node is not None:
        said += _ORDER.format(order=grouped(node))
    return said
