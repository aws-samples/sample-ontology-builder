"""What a table's rows are in time: occurrences, the current state, or dated observations.

Three tables can each answer "how many gadgets were connected in September":
- an event or history log keeps one row per occurrence (a connection, a status change),
  so a past period's rows are still there to count;
- a current-state table keeps one row per entity with its latest values (a last
  heartbeat, a current status): an entity active in September and again in October has
  only October kept, so September read from it counts fewer than were active then;
- a periodic observation keeps a snapshot per date (the table each day, a dated
  partition per day): a past day's state is read on that day's rows.

Decided here from what the analysis already measured, never by a model of its own: the
model's role and grain (interpret), the table's dated partitions (profile.partition), the
grain's uniqueness in the profile, and the time columns' names (a last-activity column
says a row is kept current). None: not one of the three, or the evidence does not say.
The question path reads it (query/settle.py) to answer a past period from a history and
to say so where only the current state reaches it.
"""

from typing import Literal

from core.analysis.interpret import TableInterpretation, holds_time
from core.analysis.period_active import UNIQUE_SHARE, last_activity
from core.analysis.profile import ColumnProfile, TableProfile
from core.sources.catalog import Table

TimeCharacter = Literal["event", "current_state", "periodic"]


def _unique(column: str, profiles: dict[str, ColumnProfile]) -> bool:
    seen = profiles.get(column)
    return bool(seen and seen.non_null and seen.distinct >= UNIQUE_SHARE * seen.non_null)


def time_character(
    meaning: TableInterpretation | None,
    table: Table,
    profile: TableProfile | None,
    dated_keys: list[str] | None = None,
) -> TimeCharacter | None:
    """The table's time character (module docstring). `dated_keys`: its partition keys
    holding dates (profile.partition.temporal_keys), the profile's own when not given."""
    if meaning is None or meaning.role == "dictionary":
        return None
    if dated_keys is None:
        pin = profile.partition if profile else None
        dated_keys = pin.temporal_keys if pin else []
    profiles = {c.name: c for c in profile.columns} if profile else {}
    types = {c.name: c.type for c in [*table.columns, *table.partition_keys]}
    # The grain without the dated keys: what one row is within one date.
    within = [c for c in meaning.grain_columns if c not in dated_keys]
    timed = [c for c in within if c in types and holds_time(types[c], profiles.get(c))]
    if meaning.role == "event":
        return "event"
    if dated_keys:
        # A snapshot per date: the model says so, or one row per entity within a date
        # (the profile is of the newest partition).
        if meaning.role == "snapshot" or (len(within) == 1 and _unique(within[0], profiles)):
            return "periodic"
        return None
    if timed:
        # One row per entity and time: a dated observation when the model says the rows
        # are states, else an occurrence at that time.
        return "periodic" if meaning.role == "snapshot" else "event"
    if len(within) == 1 and _unique(within[0], profiles):
        concept = any(within[0] in c.identifier_columns for c in meaning.concepts)
        said = {c.column: c.description for c in meaning.columns}
        kept_current = any(
            last_activity(c.name, c.description, said.get(c.name, "")) for c in table.columns
        )
        if concept or kept_current:
            return "current_state"
    return None
