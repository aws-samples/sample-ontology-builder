"""Why a spec is not compiled: a code and its values, as a note is (query/notes.py).

Three kinds, three types. `ResolveError`: a name, a path or a date the knowledge does
not bind to one thing. `Unsupported`: a combination the compiler does not compute; both
are said to the person, and to the model on a retry, from the code. `PlanBug`: a plan
function built a plan that breaks an invariant; never a refusal, a test must catch it
and in operation it is an alarm.

The codes are a closed set: a code not listed in query/refusals.py cannot be raised.
"""

from typing import Any

from knoria_core.query import refusals

CODES = frozenset(refusals.KO)


class _Coded(Exception):
    def __init__(self, code: str, **params: Any) -> None:
        if code not in refusals.KO:
            raise ValueError(f"unknown refusal {code!r}")
        self.code = code
        self.params = params
        super().__init__(f"{code}: {self.text}")

    @property
    def text(self) -> str:
        """In Korean, for the person and a model's retry."""
        return refusals.KO[self.code].format(**self.params)


class PlanRefusal(_Coded):
    """A spec refused with a code: what the person (or the model's retry) is told."""


class ResolveError(PlanRefusal):
    """A name, path or date the knowledge does not bind to one thing."""


class Unsupported(PlanRefusal):
    """A combination the compiler does not compute."""


class PlanBug(_Coded):
    """A plan that breaks an invariant: the plan function's mistake, never a refusal."""
