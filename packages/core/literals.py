"""A literal as compared with another: a number by its exact value, never a float's.

"4.0" and "4" are one value, and so are "1e6" and "1000000"; 1000001 and 1000002 are
two, as their rows are (2026-10-22 review: formatted through float `:g`, both read
1e+06, and a document's condition was judged the metric's). Text is trimmed and case
folded; one that reads as no finite number is that text.
"""

from decimal import Decimal, InvalidOperation

# A number's exponent beyond this is written as it was given, not expanded digit by digit.
_EXPONENT_LIMIT = 64


def exact_literal(value: str) -> str:
    """`value` as compared: a finite number written in its plain, exact shortest form
    ("-0" as "0"), anything else trimmed and case folded."""
    text = value.strip().casefold()
    try:
        number = Decimal(text)
    except InvalidOperation:
        return text
    if not number.is_finite():
        return text
    if number.is_zero():
        return "0"
    normal = number.normalize()
    if abs(normal.as_tuple().exponent) > _EXPONENT_LIMIT or normal.adjusted() > _EXPONENT_LIMIT:
        return str(normal)
    return format(normal, "f")
