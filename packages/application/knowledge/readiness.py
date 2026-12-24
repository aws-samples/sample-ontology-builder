"""What the code deployed expects of a project's knowledge that a version published before it
may lack, and the once-only step that brings it (2026-12-08 audit, its second priority: that
the code supports a reading is not that the knowledge is ready for it). Solar's version 6
knew `irradiance_types` as one list, though the compiler reads a tuple's positions since
6b1211c1: the fourth entry a question asked for was nowhere in its catalog.

Each refresh says since when the code expects it, what of a project's knowledge lacks it
(read only, `lacking`), and the step that brings it: a candidate version a person promotes,
or the registered definitions carried. A feature whose code expects knowledge of its own is
added here with it, so a deploy knows which projects to refresh (knoria_ops
knowledge-readiness)."""

from collections.abc import Callable
from dataclasses import dataclass

from application.knowledge.json_field_refresh import unprofiled, unsought
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.same_rows import never_read


@dataclass(frozen=True)
class Refresh:
    """One thing the code expects of the knowledge, and the step that brings it."""

    name: str
    # The commit and the day the code expects it from.
    since: str
    expects: str
    # The once-only step, {project} its project.
    step: str


JSON_FIELDS = Refresh(
    "json-fields",
    "6b1211c1 2026-12-05",
    "each JSON column read for its fields beyond keys (a tuple's positions, JSON written as "
    "text) and each field profiled",
    "knoria_ops json-fields {project} --prepare, then knoria_ops promote",
)
DOCUMENT_FORMULAS = Refresh(
    "document-formulas",
    "2026-12-08",
    "each registered document definition holding the formula its segment writes",
    "knoria_ops formulas-backfill --project {project} --apply",
)
DOCUMENT_WORDS = Refresh(
    "document-words",
    "2026-12-24",
    "the version saying which documents gave each of its texts: until it does, a member kept "
    "to part of the data is shown no text that a change ever wrote",
    "knoria_ops document-words --project {project} --apply",
)
SAME_ROWS = Refresh(
    "same-rows",
    "2026-12-25",
    "the relationships between two tables read for whether each row reaches one row by all of "
    "them: until they are, a question that names none is asked which it means, and a "
    "calculation a document writes across them is not computed",
    "knoria_ops same-rows {project} --apply",
)
REFRESHES = (JSON_FIELDS, DOCUMENT_FORMULAS, DOCUMENT_WORDS, SAME_ROWS)


def json_lacking(snapshot: KnowledgeSnapshot) -> list[str]:
    """The JSON columns ("table.column") the knowledge never read beyond keys or whose
    fields no profile measured (json_field_refresh)."""
    found: list[str] = []
    for table in snapshot.tables:
        columns = [c for c, _ in unprofiled(table)] + unsought(table)
        found += [f"{table.id}.{c}" for c in dict.fromkeys(columns)]
    return found


def lacking(
    snapshot: KnowledgeSnapshot | None, formulas_due: Callable[[], int], says_whose: bool
) -> dict[str, list[str]]:
    """What of a project each refresh finds lacking (none: ready): its JSON columns, the
    number of its registered definitions a formula would be carried onto (`formulas_due`:
    formulas_backfill's count, nothing written), the version itself where it does not say
    which documents gave its texts (`says_whose`: evidence.says_whose), and by source the
    pairs of tables whose relationships were never compared."""
    found: dict[str, list[str]] = {}
    if snapshot is not None and (columns := json_lacking(snapshot)):
        found[JSON_FIELDS.name] = columns
    if (due := formulas_due()) > 0:
        found[DOCUMENT_FORMULAS.name] = [f"{due} definition row(s)"]
    if snapshot is not None and not says_whose:
        found[DOCUMENT_WORDS.name] = [f"v{snapshot.version}"]
    if snapshot is not None and (unread := never_read(snapshot)):
        found[SAME_ROWS.name] = [f"{n} pair(s) of tables of {s}" for s, n in unread.items()]
    return found
