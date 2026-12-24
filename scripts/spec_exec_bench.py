"""Does a question in words come back as the answer its asker meant? The QuerySpec's third
guarantee, measured by running it: a hand-written spec can say a feature (unit tests),
the compiler computes what a spec says (the oracle, mutation), and here, the question
asked of the real intent model with the production prompt, its spec compiled, run on
DuckDB as Trino runs it, and its rows held to rows worked out by hand.

The data is small and made to discriminate: on it a wrong reading cannot give the right
answer (trader A has 1 trade of 10, B has 3 of 30: 25 a trade, 20 a trader). Each case
has a near twin changing one thing of its question (over / at least, each row / each
person, the same record / some record), so a pair is one reading told apart. The cases
are data, a world to a file (scripts/tests/fixtures/spec_exec/*.json): its tables, built
by the helpers the core tests use (test_query_semantics: table, column, join, snapshot),
its rows, and its cases, each with a question in Korean and English, the definitions the
person already gave in a reply (as `answered`, the words added as terms), the expected
rows and the one-line sum that gave them. A case marked `until` needs a unit not on main
yet: it shows when that unit starts passing. A case of a chain of steps may have a twin
for each step (`twin` a list, each naming it back), so a pass of each tells that step was
read as asked. A follow-up names the question asked before it (`previous`, with its own
expected rows): that is asked first, and the case is asked after it in one conversation,
as the question runner asks one (conversation_state: the turns before it and the answer
it builds on; the definitions told, told in reply to the question before it: told_earlier);
a case whose rows are said to be only these columns (`only`) fails an answer with a column
more (a follow-up asked to leave one out). A case marked `"expect": "ask"` is right when the
reading asks back (a word the answer needs that nothing given defines) and wrong when it
answers, whatever rows it gives; its twin, the same question with what it lacked told,
expects rows. A follow-up's reference spec is an edit of the answer before it (`changed`:
what of that spec it removes or replaces, spec_edit), read with the definitions told by
then. Two joins of the same tables (two roles) are told apart by their own ids
([child, parent, pairs, {"id": ...}]). A world may hold documents' definitions
(`documents`: each a word, its meaning in the document's words, and its kind), held as a
project holds those its documents' analysis read (each formula's columns bound to the
catalog: document_definitions.formulas) and given to each question saying their words as
the question runner gives them (conversation_state.with_documents): a formula the
question says, the person never told.

Each case is asked through core.query.answer.answer, the entry the product writes a
QuerySpec by (the model engine, the review, the retries), with the QuerySpec path alone
(no later path) and its SQL run on DuckDB (test_query_semantics.on_duck). Its rows are
compared as the oracle compares them (oracle.engine: exact values exact, two floats
within 1e-6, a midnight its day; rows in any order unless the case says ordered), on the
answer's columns that give them (a column more is said, not failed). What is recorded of
each run: the specs written, the SQL, the rows, and pass, or where it failed:

- previous: the question a follow-up builds on did not end with its own rows (the
  follow-up is not asked);
- asked_back: it asked a question back; refused: it said the question cannot be
  answered (a shape or data it does not have); split: it split the question;
- invalid: the model's spec did not validate (or did not hold to the question's words);
  compile_error: the plan compiler refused the spec; run_error: its SQL did not run;
  doubted: the review refused the answer; empty: its figures came back empty;
  model_error: the model's service failed (throttled, timed out);
- wrong_rows: answered, with other rows;
- answered: answered a case that expects a question back;
- unasked: the ceiling was reached before or within the case (not counted).

Every spec the model wrote is kept, each with why the one before it was sent back, so a
pass on the first spec is told from one after a repair. Beside a failure, the last
answerable spec is run alone (oracle.engine.execute), so a right spec the gate refused is
told from a wrong one. Each case on main also has a spec written by hand (`spec`): --check
asks it through the answer path with no model and holds it to the expected rows, and its
twin's spec to other rows, so the sums written by hand and the pair's discrimination are
held to main's compiler too.

The model is the product's default (application.settings), a Claude model only; the data
is made up, no one's. Cost is held in code (model_budget.Budgeted): --max-usd and
--max-calls stop the run before the call that would pass either. A JSON report goes to
<git common dir>/knoria/spec-exec/<UTC>-<HEAD>.json (beside prompt-ab's, never in git).

    mise run spec-exec [-- --max-usd 10 --cases 'trades*' --languages ko,en --repeat 3]
    mise run spec-exec -- --check      (the case files held to their rules; no model)
"""

import argparse
import contextlib
import fnmatch
import importlib
import itertools
import json
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from model_budget import Budgeted, BudgetSpent, cost

from core.query.answer import ROUTE_UNWRITTEN
from core.query.context import ContextTooLarge, EmptyBlock, ModelBusy
from core.query.record_source import REQUIRED
from core.query.spec_attempt import SENT_BACK

if TYPE_CHECKING:
    from core.knowledge.model import KnowledgeSnapshot
    from core.query.answer import Answer
    from core.query.engines import Authored, SpecEngine, SpecRequest
    from core.query.held import HeldDefinition
    from core.query.previous_answer import PreviousAnswer
    from core.query.spec import QuerySpec
    from core.query.spec_edit import SpecEdit

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "scripts" / "tests" / "fixtures" / "spec_exec"
# The core tests' folder: its helpers build the knowledge and run the SQL (on_duck), its
# oracle compares the rows.
TESTS = ROOT / "packages" / "core" / "tests"
LANGUAGES = ("ko", "en")

# Where a run ended: pass, or the stage it failed at (the module's docstring).
STAGES = (
    "pass",
    "wrong_rows",
    "answered",
    # A live run's mint of a told definition (terms.term_from_text) not the case's own
    # structure, held whole: told apart from a spec written wrong.
    "mint_wrong",
    "previous",
    "asked_back",
    "refused",
    "split",
    "invalid",
    "compile_error",
    "run_error",
    "doubted",
    "empty",
    "model_error",
    "other",
    "unasked",
)
# What a case's right reading ends in (Case.expect).
EXPECTS = ("rows", "ask")
# A failure of the QuerySpec path (Fallthrough.kind) -> its stage.
FELL = {
    "compile": "compile_error",
    "crash": "compile_error",
    "run": "run_error",
    "doubted": "doubted",
    "empty": "empty",
    "shape": "refused",
    "not_answerable": "refused",
    ROUTE_UNWRITTEN: "refused",
    # A question the plan held from every later path (answer._relationship_unkept): its
    # refusal, by the code it was held for.
    "plan_refused": "refused",
    # The model's spec did not validate, or did not hold to the question's words.
    "intent": "invalid",
    SENT_BACK: "invalid",
    "period.unstated": "invalid",
    "period.unheld": "invalid",
    REQUIRED: "invalid",
    ContextTooLarge.code: "model_error",
    ModelBusy.code: "model_error",
    EmptyBlock.code: "model_error",
}


def reports(root: Path = ROOT) -> Path:
    """<git common dir>/knoria/spec-exec: beside prompt-ab's reports, every worktree's,
    never in git."""
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return Path(common) / "knoria" / "spec-exec"


def default_model() -> str:
    """The model the product answers questions with (Settings.llm_model_id's default)."""
    from application.settings import Settings

    model: str = Settings.model_fields["llm_model_id"].default
    return model


def claude_only(model: str) -> str:
    if "anthropic.claude" not in model:
        raise SystemExit(f"spec-exec: {model} is not a Claude model; the bench asks Claude only")
    return model


def helpers() -> tuple[ModuleType, ModuleType]:
    """The core tests' helpers (test_query_semantics) and the oracle's engine, imported
    from their folder as the tests import them."""
    if str(TESTS) not in sys.path:
        sys.path.append(str(TESTS))  # after every other path: it shadows none
    return importlib.import_module("test_query_semantics"), importlib.import_module("oracle.engine")


# The cases.


@dataclass(frozen=True)
class Case:
    id: str
    world: str
    # The reading the case and its twins tell apart (a label shared by the pair): one
    # twin, or one for each step of a chain, each naming this case among its own.
    reading: str
    twins: tuple[str, ...]
    questions: dict[str, str]
    expected: list[list[Any]]
    derivation: str
    ordered: bool = False
    # The answer shows only the expected columns: a column more is wrong (a follow-up
    # asked to leave one out), not said.
    only: bool = False
    # Other row sets that are also right (a reading the words leave open).
    either: list[list[list[Any]]] = field(default_factory=list)
    # The expected rows of a language whose answer names its own words (a label the
    # question gives), by language; the others' are `expected`.
    by_language: dict[str, list[list[Any]]] = field(default_factory=dict)
    # The definitions the person already gave in a reply: {"term", "meaning"}, each a
    # text or one by language.
    told: list[dict[str, Any]] = field(default_factory=list)
    # The spec features a right answer needs.
    uses: list[str] = field(default_factory=list)
    # A unit not on main the case needs ("" none): expected to fail until it lands.
    until: str = ""
    # What a right reading ends in: rows (`expected`), or a question back ("ask": no rows
    # expected, any answer wrong).
    expect: str = "rows"
    # A spec written by hand that gives the expected rows on main (None for a case of a
    # unit not on main): the case's own check that its rows are a reading main can say,
    # and the scripted engine's answer (--check). One by language when it quotes the
    # question (a period's quote).
    spec: dict[str, Any] | None = None
    # The question asked before it in the conversation, with its own expected rows and
    # spec: the answer this case, a follow-up, builds on.
    previous: Case | None = None
    # A follow-up's record of what of the answer before it its reference spec removes or
    # replaces (spec_edit.SpecChange), the rest kept.
    changed: list[dict[str, Any]] = field(default_factory=list)

    def spec_in(self, language: str) -> dict[str, Any] | None:
        if self.spec is None or "answerable" in self.spec:
            return self.spec
        found: dict[str, Any] | None = self.spec.get(language)
        return found

    def rows_in(self, language: str) -> list[list[Any]]:
        return self.by_language.get(language, self.expected)

    def told_in(self, language: str) -> list[dict[str, str]]:
        """The told definitions in the question's language."""
        return [
            {
                k: (v.get(language) or v["ko"]) if isinstance(v, dict) else v
                for k, v in t.items()
                if k in ("term", "meaning")
            }
            for t in self.told
        ]


@dataclass
class World:
    name: str
    snapshot: KnowledgeSnapshot
    rows: dict[str, list[tuple[Any, ...]]]
    cases: list[Case]
    # The column types by table, the rows' values read by them.
    types: dict[str, dict[str, str]] = field(default_factory=dict)
    # The documents' definitions it holds ({"word", "meaning", "kind"}), as written.
    documents: list[dict[str, Any]] = field(default_factory=list)


def _typed(value: Any, type_: str) -> Any:
    if value is None:
        return None
    if type_ == "date":
        return date.fromisoformat(value)
    if type_ == "timestamp":
        return datetime.fromisoformat(value)
    return value


def read_world(path: Path) -> World:
    """A world file: its tables built by the core tests' helpers, its rows typed by their
    columns, its cases."""
    semantics, _ = helpers()
    data = json.loads(path.read_text(encoding="utf-8"))
    tables = []
    types: dict[str, dict[str, str]] = {}
    for t in data["tables"]:
        columns = [
            semantics.column(c["name"], c["type"], c["role"], **_extra(c, {"name", "type", "role"}))
            for c in t["columns"]
        ]
        tables.append(
            semantics.table(t["id"], columns, t.get("role", "event"), **_extra(t, _TABLE_KEYS))
        )
        types[t["id"]] = {c["name"]: c["type"] for c in t["columns"]}
    # A join is [child, parent, pairs], with what it is besides when two relate the same
    # tables (its own id, its coverage): [child, parent, pairs, {"id": ...}].
    joins = [
        semantics.join(j[0], j[1], *[tuple(p) for p in j[2]]).model_copy(
            update=j[3] if len(j) > 3 else {}
        )
        for j in data.get("joins", [])
    ]
    documents = data.get("documents", [])
    snapshot = with_documents_read(semantics.snapshot(tables, joins), documents)
    rows = {
        table: [
            tuple(_typed(v, kind) for v, kind in zip(r, types[table].values(), strict=True))
            if len(r) == len(types[table])
            else tuple(r)  # said by problems()
            for r in found
        ]
        for table, found in data["rows"].items()
    }
    name = path.stem
    cases = [_case(c, name) for c in data["cases"]]
    return World(name, snapshot, rows, cases, types, documents)


# The document a world's definitions are said in.
DOCUMENT = "spec-exec-documents"


def with_documents_read(
    snapshot: KnowledgeSnapshot, documents: list[dict[str, Any]]
) -> KnowledgeSnapshot:
    """The knowledge holding a world's documents' definitions as the question runner
    holds a project's: each read for its formula's columns (formulas, as the documents'
    analysis reads them), those for questions (for_questions). The knowledge itself for
    none."""
    from core.knowledge.document_definitions import DocumentDefinition, for_questions, formulas

    if not documents:
        return snapshot
    read = [
        formulas(snapshot, DocumentDefinition(document_id=DOCUMENT, document_name=DOCUMENT, **d))
        for d in documents
    ]
    held = snapshot.model_copy()
    held._document_definitions = for_questions(held, read)
    return held


def _case(c: dict[str, Any], world: str) -> Case:
    twin = c.get("twin", [])
    before = c.get("previous")
    expected = c.get("expected", {})
    return Case(
        id=c["id"],
        world=world,
        reading=c["reading"],
        twins=(twin,) if isinstance(twin, str) else tuple(twin),
        questions=c["question"],
        expected=expected.get("rows", []),
        derivation=c.get("derivation", ""),
        ordered=expected.get("ordered", False),
        only=expected.get("only", False),
        either=expected.get("either", []),
        by_language=expected.get("by_language", {}),
        told=c.get("told", []),
        uses=c.get("uses", []),
        until=c.get("until", ""),
        spec=c.get("spec"),
        expect=c.get("expect", "rows"),
        changed=c.get("changed", []),
        # The question before it: a case of its own words, rows and spec, asked first.
        previous=(
            _case(
                {"id": f"{c['id']}/previous", "reading": c["reading"], "told": c.get("told", [])}
                | before,
                world,
            )
            if before is not None
            else None
        ),
    )


_TABLE_KEYS = {"id", "role", "columns"}


def _extra(item: dict[str, Any], taken: set[str]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k not in taken}


def worlds(folder: Path = CASES) -> list[World]:
    return [read_world(p) for p in sorted(folder.glob("*.json"))]


def problems(found: list[World]) -> list[str]:
    """What breaks the case files' rules: an id once across all files; a twin (or each
    of its twins) in its file, naming it back, of the same reading, with other expected
    rows (or the pair tells nothing apart); a derivation; a question in each language; a
    told definition in words; every value a code column holds listed among its values
    (what the model is shown of it); every row as wide as its table; a reference spec for
    each case on main (`spec`), and for the question a follow-up on main builds on; that
    question's own words, rows and derivation; a case expecting a question back expects
    no rows, its twin rows; a document's definition in words, of one word."""
    said: list[str] = []
    seen: Counter[str] = Counter(c.id for w in found for c in w.cases)
    said += [f"{id}: two cases of one id" for id, n in seen.items() if n > 1]
    for world in found:
        by_id = {c.id: c for c in world.cases}
        words = Counter(str(d.get("word", "")).casefold() for d in world.documents)
        for d in world.documents:
            if not str(d.get("word", "")).strip() or not str(d.get("meaning", "")).strip():
                said.append(f"{world.name}: a document's definition without its words")
            elif words[str(d["word"]).casefold()] > 1:
                said.append(f"{world.name}: two documents' definitions of {d['word']}")
        for case in world.cases:
            if not case.twins:
                said.append(f"{case.id}: no twin")
            for name in case.twins:
                twin = by_id.get(name)
                if twin is None:
                    said.append(f"{case.id}: its twin {name} is not in {world.name}")
                elif case.id not in twin.twins:
                    said.append(
                        f"{case.id}: its twin {twin.id} names {', '.join(twin.twins)} as its own"
                    )
                elif twin.reading != case.reading:
                    said.append(f"{case.id}: its twin {twin.id} is of another reading")
                elif case.expect not in EXPECTS:
                    said.append(f"{case.id}: expects {case.expect!r}, not one of {EXPECTS}")
                elif case.expect == "ask" and (case.expected or twin.expect == "ask"):
                    said.append(f"{case.id}: a question back expects no rows and a twin of rows")
                elif case.expect == twin.expect and any(
                    _same_rows(case.rows_in(language), twin.rows_in(language))
                    for language in LANGUAGES
                ):
                    said.append(f"{case.id}: its twin {twin.id} expects the same rows")
            if case.spec is None and not case.until:
                said.append(f"{case.id}: no reference spec (a case on main has one)")
            said += _turn_problems(case) + _held_problems(world, case)
            if case.previous is not None:
                said += _turn_problems(case.previous) + _held_problems(world, case.previous)
                if case.previous.spec is None and not case.until:
                    said.append(f"{case.previous.id}: no reference spec (a case on main has one)")
        for table in world.snapshot.tables:
            names = [c.name for c in table.columns]
            for row in world.rows.get(table.id, []):
                if len(row) != len(names):
                    said.append(f"{world.name}: a row of {table.id} is not {len(names)} wide")
            for i, c in enumerate(table.columns):
                if c.role != "code":
                    continue
                held = {r[i] for r in world.rows.get(table.id, []) if r[i] is not None}
                if missing := held - set(c.values):
                    said.append(f"{world.name}: {table.id}.{c.name} values lack {sorted(missing)}")
    return said


def _held_problems(world: World, case: Case) -> list[str]:
    """A told definition written as a structure (`told[].definition`) that the code does not
    hold whole from its words, in each language."""
    said: list[str] = []
    for language in LANGUAGES:
        minted = minted_told(world.snapshot, case, language)
        for raw, mint in zip(case.told, minted, strict=True):
            if "definition" in raw and (mint is None or not mint.whole):
                said.append(f"{case.id}: its told definition is not held whole in {language}")
    return said


def _turn_problems(case: Case) -> list[str]:
    """A question's own words, derivation, told definitions and rows of one width."""
    said: list[str] = []
    if not case.derivation.strip():
        said.append(f"{case.id}: no derivation")
    for language in LANGUAGES:
        if not case.questions.get(language, "").strip():
            said.append(f"{case.id}: no {language} question")
    for language in LANGUAGES:
        for told in case.told_in(language):
            if not told.get("term", "").strip() or not told.get("meaning", "").strip():
                said.append(f"{case.id}: a told definition without its {language} words")
    widths = {len(r) for language in LANGUAGES for r in case.rows_in(language)}
    if len(widths) > 1:
        said.append(f"{case.id}: expected rows of different widths")
    return said


def _same_rows(a: list[list[Any]], b: list[list[Any]]) -> bool:
    key: Callable[[list[Any]], str] = lambda r: json.dumps(r, sort_keys=True, default=str)  # noqa: E731
    return sorted(map(key, a)) == sorted(map(key, b))


def picked(found: list[World], patterns: str) -> list[tuple[World, Case]]:
    """The cases a --cases filter names (a comma list of patterns on a case's id, its
    reading, its world or the unit it waits for), every case for none."""
    wanted = [p for p in patterns.split(",") if p.strip()]
    return [
        (w, c)
        for w in found
        for c in w.cases
        if not wanted
        or any(
            fnmatch.fnmatch(x, p.strip())
            for p in wanted
            for x in (c.id, c.reading, w.name, c.until)
            if x
        )
    ]


# Comparing the rows.


def _number(text: str) -> Any:
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def cells(column: list[Any], expected: list[Any]) -> list[Any]:
    """An answer column's cells as the expected column's values are typed: a numeric
    column's texts read as numbers (an integer as one), any other kept as written (a day
    read as one by the oracle's plain)."""
    numeric = any(isinstance(v, int | float) and not isinstance(v, bool) for v in expected)
    return [_number(v) if numeric and isinstance(v, str) else v for v in column]


def matched(case: Case, rows: list[list[Any]], language: str = "ko") -> tuple[bool, str, list[int]]:
    """Whether the answer's rows are the expected ones, on the answer columns that give
    them (each expected column one of the answer's, in any order; a column more is
    allowed, unless the case shows only its columns): the oracle's comparison
    (oracle.engine.compare), and in order when the case is ordered. The columns used, and
    when none give them, why (the answer's own columns in their order compared)."""
    _, engine = helpers()
    interpreter = importlib.import_module("oracle.interpreter")
    expected = case.rows_in(language)
    width = len(expected[0]) if expected else len(rows[0]) if rows else 0
    wide = len(rows[0]) if rows else width
    if any(len(r) != wide for r in rows):
        return False, "answer rows of different widths", []
    if wide < width or (case.only and wide > width):
        return False, f"width: {wide} columns, expected {width}", []
    readings = [expected, *case.either]

    def compared(columns: Sequence[int]) -> str | None:
        found = None
        for reading in readings:
            projected = _projected(rows, columns, reading)
            want = interpreter.Answer(
                labels=[""] * width,
                keys=0,
                rows=[interpreter.Row(tuple(r)) for r in reading],
            )
            found = engine.compare(want, projected)
            if found is None and case.ordered:
                found = _in_order(engine, reading, projected)
            if found is None:
                return None
        return found

    if not rows and not expected:
        return True, "", []
    first: str | None = None
    for columns in itertools.permutations(range(wide), width):
        problem = compared(columns)
        if problem is None:
            return True, "", list(columns)
        if first is None:
            first = problem
    own = compared(list(range(width))) if wide == width else first
    return False, own or first or "no rows", []


def _projected(
    rows: list[list[Any]], columns: Sequence[int], expected: list[list[Any]]
) -> list[tuple[Any, ...]]:
    by_column = [
        cells([r[j] for r in rows], [e[i] for e in expected]) for i, j in enumerate(columns)
    ]
    return [tuple(c[k] for c in by_column) for k in range(len(rows))]


def _in_order(
    engine: ModuleType, expected: list[list[Any]], got: list[tuple[Any, ...]]
) -> str | None:
    for i, (want, row) in enumerate(zip(expected, got, strict=True)):
        if not all(engine.same(a, b) for a, b in zip(want, row, strict=True)):
            return f"order: row {i + 1} is {row!r}, expected {tuple(want)!r}"
    return None


# Asking.


class CaseClient:
    """One case's model client over the run's (the ceiling's): its calls and their cost
    counted, and whether a call was not made for the ceiling (the case is then unasked:
    a path that swallows a failed call, the review's, would otherwise pass it unread)."""

    def __init__(self, client: Any, max_calls: Callable[[], bool]) -> None:
        self.client, self.over_calls = client, max_calls
        self.calls, self.usd, self.cut = 0, 0.0, False
        # Calls the model's service failed (throttled, timed out): the case's failure is
        # then the service's, not the reading's.
        self.failed: list[str] = []
        self._lock = threading.Lock()

    def converse(self, **request: Any) -> Any:
        if self.over_calls():
            with self._lock:
                self.cut = True
            raise BudgetSpent("stopped at --max-calls")
        try:
            response = self.client.converse(**request)
        except BudgetSpent:
            with self._lock:
                self.cut = True
            raise
        except Exception as error:
            with self._lock:
                self.calls += 1
                self.failed.append(f"{type(error).__name__}: {str(error)[:200]}")
            raise
        with self._lock:
            self.calls += 1
            with contextlib.suppress(BudgetSpent):
                self.usd += cost(response.get("usage", {}), request.get("modelId", ""))
        return response


class Calls:
    """The run's calls, held to --max-calls: a call past it is not made."""

    def __init__(self, most: int | None) -> None:
        self.most, self.made = most, 0
        self._lock = threading.Lock()

    def over(self) -> bool:
        with self._lock:
            if self.most is not None and self.made >= self.most:
                return True
            self.made += 1
            return False


@dataclass
class Recording:
    """The engine the answer path asks, each spec it wrote (or why it wrote none) kept."""

    engine: SpecEngine
    written: list[dict[str, Any]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.engine.name

    def author(self, request: SpecRequest) -> Authored:
        # Why the spec before did not hold, as the answer path sent it back.
        why = {"sent_back": str(request.failed[1])[:600]} if request.failed else {}
        try:
            authored = self.engine.author(request)
        except Exception as error:
            self.written.append(why | {"error": f"{type(error).__name__}: {str(error)[:400]}"})
            raise
        spec = authored.spec.model_dump(mode="json", exclude_defaults=True)
        self.written.append(why | {"spec": spec})
        return authored


# Where the bench's told definitions come from: one conversation of its own.
TOLD_SOURCE = "conversation:spec-exec"
# A reference spec's held definition, by the place of its told definition ("told:0"):
# replaced by that definition's id in the question's language (held_ids).
TOLD_REF = "told:"


def minted_told(
    snapshot: KnowledgeSnapshot, case: Case, language: str
) -> list[HeldDefinition | None]:
    """Each told definition's expected structure (`told[].definition`), minted by the code
    as a reply's is (plan/held.minted) from its words in `language`: what --check holds a
    case to, no model asked. None where a told definition writes none."""
    from core.query.plan.held import minted
    from core.query.spec import Condition, ConditionTree, Expression

    found: list[HeldDefinition | None] = []
    others: dict[str, HeldDefinition] = {}
    for raw, words in zip(case.told, case.told_in(language), strict=True):
        written = raw.get("definition")
        if written is None:
            found.append(None)
            continue
        condition = written.get("condition")
        held = minted(
            snapshot,
            term=words["term"],
            source=TOLD_SOURCE,
            words=" ".join(words["meaning"].split()),
            table=written.get("table"),
            figure=Expression.model_validate(written["figure"]) if "figure" in written else None,
            condition=(
                None
                if condition is None
                else Condition.model_validate(condition)
                if "column" in condition
                else ConditionTree.model_validate(condition)
            ),
            others=others,
        )
        if held is not None:
            others[held.id] = held
        found.append(held)
    return found


def held_ids(case: Case, language: str) -> dict[str, str]:
    """`told:N` -> the id its definition is held by in `language`."""
    from core.query.held import held_id

    return {
        f"{TOLD_REF}{i}": held_id(TOLD_SOURCE, t["term"])
        for i, t in enumerate(case.told_in(language))
    }


def with_ids(value: Any, ids: dict[str, str]) -> Any:
    """A reference spec with each `{"definition": "told:N"}` its held id."""
    if isinstance(value, dict):
        return {
            k: ids.get(v, v) if k == "definition" and isinstance(v, str) else with_ids(v, ids)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [with_ids(v, ids) for v in value]
    return value


def told(
    snapshot: KnowledgeSnapshot,
    case: Case,
    language: str,
    held: Sequence[HeldDefinition | None] | None = None,
) -> tuple[KnowledgeSnapshot, list[dict[str, str]]]:
    """The knowledge with the person's told definitions added as terms (as a reply adds
    them, evaluation_runner), each with its held definition (`held`: as a live run minted
    it; else the case's own, minted_told), and the `answered` the intent model is sent of
    them."""
    from core.knowledge.model import TermKnowledge
    from core.query.computed_terms import answered_word

    if not case.told:
        return snapshot, []
    if held is None:
        held = minted_told(snapshot, case, language)
    terms = [
        TermKnowledge(
            term=t["term"],
            meaning=t["meaning"],
            source=TOLD_SOURCE,
            added_by="spec-exec",
            added_at=datetime(2026, 9, 27, tzinfo=UTC),
            held=h.model_dump(mode="json") if h is not None else None,
        )
        for t, h in zip(case.told_in(language), held, strict=True)
    ]
    taught = snapshot.model_copy(update={"terms": [*snapshot.terms, *terms]})
    return taught, [answered_word(t, set()) for t in terms]


def reference_edit(case: Case) -> SpecEdit | None:
    """The record a follow-up case's reference spec is written with: it edits the answer
    before, changing what `changed` lists. None for a case asked first."""
    from core.query.spec_edit import SpecChange, SpecEdit

    if case.previous is None:
        return None
    changed = [SpecChange.model_validate(c) for c in case.changed]
    return SpecEdit(edits_previous=True, changed=changed)


def minted_live(
    snapshot: KnowledgeSnapshot, case: Case, language: str, client: Any, model: str
) -> tuple[list[HeldDefinition | None], list[str]]:
    """Each told definition minted by the model from its words (terms.term_from_text, as a
    reply is), and the words of those not held whole as the case's own structure."""
    from core.query.held import held_of
    from core.query.plan.held import canonical
    from core.query.spec import Clarification
    from core.query.terms import term_from_text

    expected = minted_told(snapshot, case, language)
    found: list[HeldDefinition | None] = []
    wrong: list[str] = []
    for raw, words, want in zip(case.told, case.told_in(language), expected, strict=True):
        written = raw.get("definition")
        if written is None:
            found.append(None)
            continue
        asked = Clarification(
            term=words["term"],
            question=words["term"],
            reads_as="computed" if "figure" in written else "condition",
        )
        term = term_from_text(
            asked,
            words["meaning"],
            snapshot,
            client,
            model,
            source=TOLD_SOURCE,
            added_by="spec-exec",
        )
        got = held_of(term)
        found.append(got)
        if (
            got is None
            or want is None
            or not got.whole
            or canonical(_structure(got)) != canonical(_structure(want))
        ):
            wrong.append(words["term"])
    return found, wrong


def _structure(held: HeldDefinition) -> Any:
    return held.figure if held.figure is not None else held.condition


def stage_of(found: Answer, written: list[dict[str, Any]]) -> tuple[str, str]:
    """Where an answer that is not rows ended, and its code."""
    if found.status == "needs_clarification":
        return "asked_back", found.clarification.term if found.clarification else ""
    if found.status == "split":
        return "split", ""
    if found.status == "chat":
        return "refused", "chat"
    fell = next((f for f in reversed(found.fallthrough) if f.engine == "queryspec"), None)
    code = (fell.code if fell else "") or (found.refusal.code if found.refusal else "")
    if fell is None:
        last = written[-1] if written else {}
        return ("invalid" if "error" in last else "other"), code or found.status
    return FELL.get(fell.kind, "other"), code or fell.kind


def run_case(
    world: World,
    case: Case,
    language: str,
    *,
    client: Any,
    model: str,
    engine: SpecEngine | None = None,
    review: bool = True,
    before: SpecEngine | None = None,
) -> dict[str, Any]:
    """One case asked once: the answer path's result, the stage it ended at, and its
    rows held to the expected. A follow-up's question before it is asked first (by
    `before`, else the model), held to its own rows, and the case asked after it in one
    conversation (conversation); a first answer not right ends the case at `previous`."""
    if case.previous is None:
        own, _ = _asked(
            world, case, language, client=client, model=model, engine=engine, review=review
        )
        return own
    first, shown = _asked(
        world, case.previous, language, client=client, model=model, engine=before, review=review
    )
    said = {
        "previous": {
            k: first[k]
            for k in ("question", "stage", "code", "problem", "written", "sql", "rows")
            if k in first
        }
    }
    if first["stage"] != "pass" or shown is None:
        stage = "unasked" if first["stage"] == "unasked" else "previous"
        return _head(case, language) | said | {"stage": stage, "code": first["stage"]}
    previous, history = conversation(
        case.previous.questions[language], shown, case.questions[language]
    )
    own, _ = _asked(
        world,
        case,
        language,
        client=client,
        model=model,
        engine=engine,
        review=review,
        previous=previous,
        history=history,
        told_before=True,
    )
    return own | said


def conversation(
    asked: str, shown: Answer, then: str
) -> tuple[PreviousAnswer | None, list[dict[str, str]]]:
    """A follow-up's conversation as the question runner reads one: the turn before it (a
    question and the answer shown) and the follow-up, both the asker's; the answer it
    builds on (conversation_state.previous_of) and the turns it is read in the light of
    (history_of)."""
    from application.questions.conversation_state import history_of, previous_of
    from application.questions.question_store import Question

    at = datetime(2026, 9, 27, 9, tzinfo=UTC)
    first = Question(
        id="q1",
        project_id="spec-exec",
        question=asked,
        asked_by="spec-exec",
        asked_at=at,
        status="answered",
        answer=shown,
    )
    follow = Question(
        id="q2",
        project_id="spec-exec",
        question=then,
        asked_by="spec-exec",
        asked_at=at + timedelta(minutes=1),
        status="running",
    )
    return previous_of([first, follow], follow), history_of([first, follow], follow)


def _head(case: Case, language: str) -> dict[str, Any]:
    return {
        "case": case.id,
        "world": case.world,
        "reading": case.reading,
        "twins": list(case.twins),
        "until": case.until,
        "uses": case.uses,
        "language": language,
        "question": case.questions[language],
        "told": case.told_in(language),
        "expected": case.rows_in(language),
    }


def _asked(
    world: World,
    case: Case,
    language: str,
    *,
    client: Any,
    model: str,
    engine: SpecEngine | None,
    review: bool,
    previous: PreviousAnswer | None = None,
    history: list[dict[str, str]] | None = None,
    told_before: bool = False,
) -> tuple[dict[str, Any], Answer | None]:
    """One question asked through the answer path (in a conversation: the answer it
    builds on and the turns before it), its record and the answer. `told_before`: its
    told definitions were told in the turn before it (a follow-up's, given in reply to
    the question it builds on), passed on as the question runner passes those
    (told_earlier)."""
    from application.questions.conversation_state import with_documents
    from core.query.answer import answer
    from core.query.engines import ModelSpecEngine
    from core.query.previous_answer import following

    semantics, _ = helpers()
    question = case.questions[language]
    held: list[HeldDefinition | None] | None = None
    if engine is None and any("definition" in t for t in case.told):
        # A live run mints each told definition as a reply is (the model's), held to the
        # case's own structure: a wrong mint is not a wrong spec.
        held, wrong = minted_live(world.snapshot, case, language, client, model)
        if wrong:
            return _head(case, language) | {
                "stage": "mint_wrong",
                "code": ", ".join(wrong),
                "minted": [h.model_dump(mode="json") if h else None for h in held],
            }, None
    snapshot, answered = told(world.snapshot, case, language, held)
    # The documents' definitions of the words it says, as the question runner reads a
    # question with them.
    snapshot = with_documents(snapshot, question)
    duck = semantics.on_duck(snapshot, world.rows)
    ran: list[dict[str, Any]] = []

    def run_sql(table: str, sql: str, *checked: str, **_limits: Any) -> Any:
        try:
            result = duck(table, sql, *checked)
        except Exception as error:
            ran.append({"sql": sql, "error": f"{type(error).__name__}: {str(error)[:300]}"})
            raise
        ran.append({"sql": sql, "rows": len(result.rows)})
        return result

    recording = Recording(engine or ModelSpecEngine(client, model))
    head = _head(case, language)
    started = time.monotonic()
    try:
        with following(previous):
            found = answer(
                question,
                snapshot,
                client=client,
                model_id=model,
                engine=recording,
                run_sql=run_sql,
                today=semantics.TODAY,
                answered=answered or None,
                told_earlier=[t["term"] for t in answered] if told_before else None,
                later=(),
                check=review,
                history=history or None,
            )
    except BudgetSpent:
        return head | {"stage": "unasked", "code": "budget", "written": recording.written}, None
    except Exception as error:
        return head | {
            "stage": "other",
            "code": f"{type(error).__name__}: {str(error)[:300]}",
            "written": recording.written,
            "ran": ran,
        }, None
    out = head | {
        "status": found.status,
        "message": found.message[:600],
        "written": recording.written,
        "spec": found.spec.model_dump(mode="json", exclude_defaults=True) if found.spec else None,
        "sql": found.sql,
        "columns": found.columns,
        "rows": found.rows,
        "ran": ran,
        "fallthrough": [
            {"kind": f.kind, "code": f.code, "reason": f.reason[:300], "difference": f.difference}
            for f in found.fallthrough
        ],
        "notes": [n.code for n in found.notes],
        "attempts": len(recording.written),
        "seconds": round(time.monotonic() - started, 1),
    }
    if case.expect == "ask":
        # A question back is the right reading; an answer, whatever its rows, is not.
        if found.status == "answered":
            out |= {"stage": "answered", "code": ""}
        else:
            stage, code = stage_of(found, recording.written)
            out |= {"stage": "pass" if stage == "asked_back" else stage, "code": code}
    elif found.status == "answered":
        ok, problem, columns = matched(case, found.rows, language)
        out |= {"stage": "pass" if ok else "wrong_rows", "code": "", "problem": problem}
        if ok:
            out["columns_used"] = columns
            out["extra_columns"] = len(found.rows[0]) - len(columns) if found.rows else 0
    else:
        out["stage"], out["code"] = stage_of(found, recording.written)
    if out["stage"] != "pass":
        out["spec_alone"] = spec_alone(world, case, language, found, recording.written)
    first = recording.written[0].get("spec", {}) if recording.written else {}
    if len(recording.written) > 1 and first.get("answerable"):
        # Was the reading sent back already right (a form check's turn), or mended?
        from core.query.spec import QuerySpec

        alone = alone_rows(world, case, language, QuerySpec.model_validate(first))
        out["first_spec"] = {k: v for k, v in alone.items() if k != "sql"}
    return out, found


def spec_alone(
    world: World, case: Case, language: str, found: Answer, written: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The last answerable spec written, compiled and run alone (alone_rows), held to the
    expected rows: whether the spec was right where the answer path did not serve it, or
    wrong where it did."""
    from core.query.spec import QuerySpec

    spec: QuerySpec | None = (
        found.spec if found.spec is not None and found.spec.answerable else None
    )
    if spec is None:
        last = next(
            (w["spec"] for w in reversed(written) if w.get("spec", {}).get("answerable")), None
        )
        spec = QuerySpec.model_validate(last) if last is not None else None
    return alone_rows(world, case, language, spec) if spec is not None else None


def alone_rows(
    world: World,
    case: Case,
    language: str,
    spec: QuerySpec,
    told_by: Case | None = None,
) -> dict[str, Any]:
    """A spec compiled and run as the oracle runs one (oracle.engine.execute: its sense of
    time read, compiled, run on DuckDB as Trino runs it), its relative period found
    first and its held definitions placed (plan/held.placed), no other step of the answer
    path around it; its rows held to the case's. `told_by`: the case whose told
    definitions it is read with (a twin's), the case's own by default."""
    from core.query.held import held_in
    from core.query.plan.held import placed
    from core.query.relative_days import resolved

    semantics, engine = helpers()
    snapshot, _ = told(world.snapshot, told_by or case, language)
    try:
        spec = placed(spec, held_in(snapshot)).spec
        # A relative period's days found first, as the answer path finds them.
        spec, _ = resolved(snapshot, spec, semantics.TODAY)
        rows, sql, _ = engine.execute(snapshot, spec, world.rows)
    except Exception as error:
        return {"error": f"{type(error).__name__}: {str(error)[:300]}"}
    shown = [[None if v is None else str(engine.plain(v)) for v in r] for r in rows]
    ok, problem, _ = matched(case, shown, language)
    return {"rows": shown, "matches": ok, "problem": problem, "sql": sql}


@dataclass(frozen=True)
class Scripted:
    """An engine that writes the spec given, no model: the bench's own check (the
    reference specs) and its tests."""

    spec: dict[str, Any]
    name: str = "scripted"
    # A follow-up's record of its edit (reference_edit).
    edit: SpecEdit | None = None

    def author(self, request: SpecRequest) -> Authored:
        from core.query.engines import Authored
        from core.query.spec import QuerySpec

        return Authored(QuerySpec.model_validate(self.spec), {}, edit=self.edit)


class NoModel:
    """The client of a scripted run: the review passes every answer; any other call is
    a call the scripted run was not to make."""

    def converse(self, **request: Any) -> dict[str, Any]:
        tool = request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name")
        if tool != "record_review":
            raise RuntimeError(f"a scripted run asked the model ({tool})")
        return {"output": {"message": {"content": [{"toolUse": {"input": {"answers": True}}}]}}}


def reference_problems(found: list[World]) -> list[str]:
    """Each case's reference spec, asked through the answer path with no model (Scripted),
    gives its expected rows, in each language (a follow-up after the question before it,
    asked by its own reference spec, gave that one's rows); each twin's spec gives other
    rows (the pair tells the readings apart on main's compiler too, not only in the
    sums)."""
    from core.query.spec import QuerySpec

    said: list[str] = []
    for world in found:
        by_id = {c.id: c for c in world.cases}
        for case in world.cases:
            if case.spec is None:
                continue
            for language in LANGUAGES:
                before = case.previous.spec_in(language) if case.previous else None
                own = run_case(
                    world,
                    case,
                    language,
                    client=NoModel(),
                    model="scripted",
                    engine=Scripted(
                        with_ids(case.spec_in(language) or {}, held_ids(case, language)),
                        edit=reference_edit(case),
                    ),
                    before=(
                        Scripted(with_ids(before, held_ids(case.previous, language)))
                        if before is not None and case.previous is not None
                        else None
                    ),
                )
                if own["stage"] != "pass":
                    said.append(
                        f"{case.id}/{language}: its reference spec ends {own['stage']} "
                        f"{own.get('code') or ''} {own.get('problem') or ''}".rstrip()
                    )
            for name in case.twins:
                other_case = by_id[name]
                twin = other_case.spec_in("ko")
                if twin is None or not case.expect == other_case.expect == "rows":
                    continue
                # Read with its own told definitions: a pair telling two definitions apart
                # writes one spec, and the twin's definition gives other rows.
                other = alone_rows(
                    world,
                    case,
                    "ko",
                    QuerySpec.model_validate(with_ids(twin, held_ids(other_case, "ko"))),
                    told_by=other_case,
                )
                if other.get("matches", True):
                    said.append(
                        f"{case.id}: its twin {name}'s reference spec "
                        + ("gives its rows too" if "matches" in other else other["error"])
                    )
    return said


# The run.


def measure(
    jobs: list[tuple[World, Case, str, int]],
    *,
    client: Any,
    model: str,
    workers: int,
    max_calls: int | None,
    review: bool = True,
    engine_for: Callable[[Case], SpecEngine | None] | None = None,
) -> list[dict[str, Any]]:
    """Each job asked, the first of each world alone (its catalog's prefix written to the
    cache once), the rest in parallel reading it; a job past the ceiling unasked."""
    calls = Calls(max_calls)

    def one(job: tuple[World, Case, str, int]) -> dict[str, Any]:
        world, case, language, run = job
        own = CaseClient(client, calls.over)
        found = run_case(
            world,
            case,
            language,
            client=own,
            model=model,
            engine=engine_for(case) if engine_for else None,
            review=review,
        )
        if own.cut:
            found = found | {"stage": "unasked", "code": "budget"}
        elif own.failed and found["stage"] in ("other", "model_error"):
            found = found | {"stage": "model_error", "code": own.failed[-1]}
        return found | {"run": run, "calls": own.calls, "usd": round(own.usd, 4)}

    first: dict[str, int] = {}
    for i, job in enumerate(jobs):
        first.setdefault(job[0].name, i)
    out: list[dict[str, Any]] = [{} for _ in jobs]
    for i in first.values():
        out[i] = one(jobs[i])
    rest = [i for i in range(len(jobs)) if i not in first.values()]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for i, found in zip(rest, pool.map(one, [jobs[i] for i in rest]), strict=True):
            out[i] = found
    return out


def summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Per reading: passes of the runs asked (a case of a unit not on main apart, by that
    unit); per spec feature a right answer uses (a case's `uses`); per stage: how many
    runs ended there."""
    asked = [r for r in records if r.get("stage") != "unasked"]
    by_reading: dict[str, Counter[str]] = defaultdict(Counter)
    by_until: dict[str, Counter[str]] = defaultdict(Counter)
    for r in asked:
        into = by_until[r["until"]] if r.get("until") else by_reading[r["reading"]]
        into["total"] += 1
        into["pass"] += r["stage"] == "pass"
    by_feature: dict[str, Counter[str]] = defaultdict(Counter)
    for r in asked:
        for feature in r.get("uses", []) if not r.get("until") else ():
            by_feature[feature]["total"] += 1
            by_feature[feature]["pass"] += r["stage"] == "pass"
    stages = Counter(r.get("stage", "other") for r in records)
    supported = [r for r in asked if not r.get("until")]
    # A case right in one run and wrong in another (--repeat).
    outcomes: dict[tuple[str, str], set[bool]] = defaultdict(set)
    for r in asked:
        outcomes[(r["case"], r["language"])].add(r["stage"] == "pass")
    return {
        "asked": len(asked),
        "unasked": len(records) - len(asked),
        "passed": sum(r["stage"] == "pass" for r in supported),
        "supported": len(supported),
        "readings": {k: dict(v) for k, v in sorted(by_reading.items())},
        "until": {k: dict(v) for k, v in sorted(by_until.items())},
        "features": {k: dict(v) for k, v in sorted(by_feature.items())},
        "stages": {s: stages[s] for s in STAGES if stages[s]},
        "codes": dict(Counter(f"{r['stage']} {r['code']}" for r in asked if r.get("code"))),
        "unstable": sorted(f"{c}/{lang}" for (c, lang), seen in outcomes.items() if len(seen) > 1),
        # Right on the spec first written, not after a reading sent back.
        "passed_first": sum(r["stage"] == "pass" and r.get("attempts", 1) == 1 for r in supported),
        # A first spec whose rows were already right, sent back all the same.
        "sent_back_right": sum(bool(r.get("first_spec", {}).get("matches")) for r in supported),
        "silent_wrong": sorted(
            f"{r['case']}/{r['language']}" for r in supported if r["stage"] == "wrong_rows"
        ),
        "until_wrong": sorted(
            f"{r['case']}/{r['language']}"
            for r in asked
            if r.get("until") and r["stage"] == "wrong_rows"
        ),
    }


def show(totals: dict[str, Any], spent: float | None, calls: int) -> None:
    print(f"\nspec-exec: {totals['passed']}/{totals['supported']} supported runs right", end="")
    print(f", {totals['unasked']} unasked" if totals["unasked"] else "", end="")
    print(f"; {calls} model calls, ${spent:.2f}" if spent is not None else f"; {calls} calls")
    print("\nby reading (pass/total):")
    for reading, n in totals["readings"].items():
        print(f"  {reading:<40} {n.get('pass', 0)}/{n['total']}")
    if totals["until"]:
        print("until their units land (pass/total):")
        for unit, n in totals["until"].items():
            print(f"  {unit:<40} {n.get('pass', 0)}/{n['total']}")
    print("by stage:")
    for stage, n in totals["stages"].items():
        print(f"  {stage:<16} {n}")
    print(
        f"right on the first spec written: {totals['passed_first']}/{totals['supported']}"
        f" ({totals['sent_back_right']} more whose first spec, sent back, was right)"
    )
    if totals["silent_wrong"]:
        print("answered with other rows: " + ", ".join(totals["silent_wrong"]))
    if totals["until_wrong"]:
        print("answered with other rows, unit not on main: " + ", ".join(totals["until_wrong"]))
    if totals["unstable"]:
        print("right in some runs only: " + ", ".join(totals["unstable"]))


def head_commit(root: Path = ROOT) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def write(report: dict[str, Any]) -> Path:
    folder = reports()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{stamp}-{report['head'][:12]}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def model_client(workers: int) -> Any:
    """The product's Bedrock client, asked as the operator's profile (prompt_ab's)."""
    from botocore.config import Config
    from model_account import as_profile

    from adapters.models.bedrock import model_client as made

    as_profile()
    config = Config(
        read_timeout=300,
        max_pool_connections=max(4, workers * 2),
        retries={"total_max_attempts": 3, "mode": "standard"},
    )
    return made(config)


def jobs_of(
    chosen: list[tuple[World, Case]], languages: Sequence[str], repeat: int
) -> list[tuple[World, Case, str, int]]:
    return [
        (w, c, language, run)
        for run in range(repeat)
        for w, c in chosen
        for language in languages
        if c.questions.get(language)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", default="", help="patterns on case id, reading or world")
    parser.add_argument("--languages", default="ko", help="comma list of ko, en")
    parser.add_argument("--repeat", type=int, default=1, help="runs of each case")
    parser.add_argument("--max-usd", type=float, default=5.0, help="the run's cost ceiling")
    parser.add_argument("--max-calls", type=int, help="the run's model calls at most")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--model", help="a Claude model (default: the product's)")
    parser.add_argument("--no-review", action="store_true", help="skip the answer review")
    parser.add_argument("--check", action="store_true", help="check the case files; no model")
    args = parser.parse_args(argv)
    found = worlds()
    if said := problems(found):
        print("spec-exec: the case files break their rules:\n  " + "\n  ".join(said))
        return 2
    chosen = picked(found, args.cases)
    languages = [x for x in args.languages.split(",") if x]
    if unknown := set(languages) - set(LANGUAGES):
        parser.error(f"unknown languages {sorted(unknown)}")
    jobs = jobs_of(chosen, languages, args.repeat)
    if args.check:
        if said := reference_problems(found):
            print("spec-exec: reference specs do not hold:\n  " + "\n  ".join(said))
            return 1
        print(f"spec-exec: {sum(len(w.cases) for w in found)} cases in {len(found)} worlds hold")
        return 0
    if not jobs:
        parser.error(f"no case matches {args.cases!r}")
    model = claude_only(args.model or default_model())
    budgeted = Budgeted(model_client(args.workers), args.max_usd, conservative=True)
    print(f"spec-exec: {len(jobs)} runs of {len(chosen)} cases with {model}", file=sys.stderr)
    from core import prompts

    records = measure(
        jobs,
        client=budgeted,
        model=model,
        workers=args.workers,
        max_calls=args.max_calls,
        review=not args.no_review,
    )
    totals = summary(records)
    report = {
        "head": head_commit(),
        "model": model,
        "prompt_set": prompts.active_id(),
        "languages": languages,
        "repeat": args.repeat,
        "review": not args.no_review,
        "max_usd": args.max_usd,
        "max_calls": args.max_calls,
        "spent_usd": round(budgeted.spent, 4),
        "unknown_usd": round(budgeted.unknown, 4),
        "calls": budgeted.calls,
        "summary": totals,
        "records": records,
    }
    path = write(report)
    show(totals, budgeted.spent, budgeted.calls)
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
