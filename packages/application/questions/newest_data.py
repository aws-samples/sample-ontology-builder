"""Each table's newest data as it is now: a dated table's newest partition, another's newest
day, measured at most once an hour and kept beside the project. A question's model reads
what is kept; executable plans refresh only their required data before using it.
"""

import contextlib
import json
import logging
import re
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any
from typing import cast as typed_cast

from sqlglot import exp

from application.analysis.analysis_store import profile_path
from application.knowledge.knowledge_store import version_prefix
from application.questions import local_time
from application.questions.local_time import LOCAL_ZONE
from application.questions.pins import Availability, Pins, TablePin
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import every_row
from core.analysis.profile import TEMPORAL_PARTITION
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer
from core.query.dates import as_day
from core.query.evaluate import NotReadOnly
from core.query.notes import note
from core.sqltree import all_of, any_of, cast, fragment, render, string, subquery
from core.sqltree import column as col
from core.sqltree import table as table_ref

log = logging.getLogger(__name__)

# How long the newest data measured of a project's tables is taken as it is; a
# measurement that failed, only until it is tried again.
NEWEST_TTL = timedelta(hours=1)

NEWEST_RETRY = timedelta(minutes=5)

# A table with no dated partition is read whole for its newest day, once an hour: past
# this (what profiling it scanned), it is not, and an answer reading it says so.
NEWEST_DAY_MAX_SCAN = 10 * 1024**3

# A temporal partition value (profile.py's), as a regular expression Athena reads.
_DATED = TEMPORAL_PARTITION.pattern.replace("\\d", "[0-9]")

# A dated partition's rank by the time it names, newest and oldest first: names no
# catalog column can have ($ is not a character Glue allows in one).
_NEWEST_RANK, _OLDEST_RANK = "$newest", "$oldest"

_RANKS = (_NEWEST_RANK, _OLDEST_RANK)

_measurements: dict[str, threading.Lock] = {}

_measurements_lock = threading.Lock()


def _due(entry: dict[str, Any] | None, version: int) -> bool:
    """Whether a table's newest is to be measured now: never measured, measured for
    another version, an hour ago, or a few minutes after it failed."""
    if not entry or entry.get("version") != version or not entry.get("measured_at"):
        return True
    age = local_time.now() - datetime.fromisoformat(entry["measured_at"])
    return age >= (NEWEST_RETRY if entry.get("failed") else NEWEST_TTL)


def _measuring(project_id: str) -> threading.Lock:
    """The lock one measurement of a project's newest data holds at a time."""
    with _measurements_lock:
        return _measurements.setdefault(project_id, threading.Lock())


def _with_newest(
    snapshot: KnowledgeSnapshot, newest: dict[str, dict[str, Any]]
) -> KnowledgeSnapshot:
    today = local_time.now().astimezone(LOCAL_ZONE).date()
    tables = []
    for table in snapshot.tables:
        entry = newest.get(table.id, {})
        update: dict[str, Any] = {}
        day = entry.get("date")
        if day and _not_after(day, today):
            update["newest_date"] = day
            first = entry.get("earliest_date")
            if first and first <= day:
                update["earliest_date"] = first
        keys = _dated_keys(table)
        found = _partition(entry.get("partition") or {}, keys, today)
        if found and _order(found) > _order([table.latest_partition[k] for k in keys]):
            update["latest_partition"] = {
                **table.latest_partition,
                **dict(zip(keys, found, strict=True)),
            }
        latest = update.get("latest_partition", table.latest_partition)
        oldest = _partition(entry.get("earliest") or {}, keys, today)
        if oldest and _order(oldest) <= _order([latest[k] for k in keys]):
            update["earliest_partition"] = dict(zip(keys, oldest, strict=True))
        tables.append(table.model_copy(update=update) if update else table)
    return snapshot.model_copy(update={"tables": tables})


def _with_unmeasured(
    found: Answer, snapshot: KnowledgeSnapshot, newest: dict[str, dict[str, Any]]
) -> Answer:
    """`found`, saying which table it read had its newest day not measured: too large,
    or of a size no profile says."""
    try:
        from application.questions.pins import tables_read

        read = tables_read(found.sql, snapshot, found.read)
    except NotReadOnly:
        return found
    said = []
    for table in snapshot.tables:
        entry = newest.get(table.id, {})
        if table.id not in read:
            continue
        name = table.label or table.name
        if entry.get("too_large"):
            size = str(round(entry["too_large"] / 1024**3))
            said.append(note("period.newest_unmeasured", table=name, size=size))
        elif entry.get("unsized"):
            said.append(note("period.newest_unsized", table=name))
    return found.model_copy(update={"notes": [*found.notes, *said]}) if said else found


def _on(value: str, day: date) -> str | None:
    """`day` written as `value` writes a date (2026-07-29, 20260729, 2026.7.29); None for
    a form not one of these."""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        return day.isoformat()
    if re.match(r"^\d{8}$", value):
        return day.strftime("%Y%m%d")
    if re.match(r"^\d{4}\.\d{1,2}\.\d{1,2}$", value):
        return f"{day.year}.{day.month}.{day.day}"
    return None


def _as_of(snapshot: KnowledgeSnapshot, day: date) -> KnowledgeSnapshot:
    """Each table's newest data as it stood on `day`: a newest partition (of one dated
    key) or newest date later than it is `day` itself, in the table's own form. A form
    not read as a date is left as it is."""
    tables = []
    for table in snapshot.tables:
        update: dict[str, Any] = {}
        keys = _dated_keys(table)
        value = table.latest_partition[keys[0]] if len(keys) == 1 else None
        if value and not _not_after(value, day) and (moved := _on(value, day)) is not None:
            update["latest_partition"] = {**table.latest_partition, keys[0]: moved}
        newest = table.newest_date
        if newest and not _not_after(newest, day) and (moved := _on(newest, day)) is not None:
            update["newest_date"] = moved
        tables.append(table.model_copy(update=update) if update else table)
    return snapshot.model_copy(update={"tables": tables})


def _measured_as_of(
    snapshot: KnowledgeSnapshot, newest: dict[str, dict[str, Any]], day: date
) -> KnowledgeSnapshot:
    """An evaluation's actual measurement may be older than the profiled newest.

    An empty successful partition measurement means none existed within the bound.
    A failed measurement can retain known older metadata, never invent a partition
    on the requested day by clamping a later one.
    """
    tables = []
    availability = {}
    for table in snapshot.tables:
        entry = newest.get(table.id, {})
        keys = _dated_keys(table)
        latest = {
            key: value
            for key, value in table.latest_partition.items()
            if key not in keys or _not_after(value, day)
        }
        measured = bool(entry) and not any(
            entry.get(flag) for flag in ("failed", "too_large", "unsized")
        )
        newest_date = table.newest_date
        earliest_date = table.earliest_date
        if newest_date and not _not_after(newest_date, day):
            newest_date = None
        if measured:
            newest_date = None
            if keys:
                latest = {key: value for key, value in latest.items() if key not in keys}
                found = _partition(entry.get("partition") or {}, keys, day)
                if found:
                    latest.update(zip(keys, found, strict=True))
            if value := entry.get("date"):
                newest_date = value if _not_after(value, day) else None
            # Its oldest day, measured in the same read: where the data's cover begins.
            first = entry.get("earliest_date")
            if first and newest_date and first <= newest_date:
                earliest_date = first
        dated_partition = bool(_partition(latest, keys, day))
        if measured and keys:
            state = "known" if dated_partition else "empty"
        elif measured and "scanned_bytes" in entry:
            state = "known" if newest_date else "empty"
        elif dated_partition or newest_date or not table.temporal_partition_keys:
            state = "known"
        else:
            state = "unknown"
        availability[table.id] = {"state": state, "as_of": day.isoformat()}
        tables.append(
            table.model_copy(
                update={
                    "latest_partition": latest,
                    "newest_date": newest_date,
                    "earliest_date": earliest_date,
                }
            )
        )
    result = snapshot.model_copy(update={"tables": tables})
    result._data_availability = availability
    return result


def _dated_keys(table: TableKnowledge) -> list[str]:
    return [k for k in table.temporal_partition_keys if k in table.latest_partition]


def _order(values: Sequence[str]) -> tuple[str, ...]:
    """Partition values as the times they name, whether written with separators or not."""
    return tuple(re.sub(r"\D", "", v) for v in values)


def _not_after(value: str, today: date) -> bool:
    """A date or time written with or without separators, no later than `today`."""
    return re.sub(r"\D", "", value)[:8] <= today.strftime("%Y%m%d")


def _dated_tuple(values: Sequence[str], today: date) -> bool:
    return all(TEMPORAL_PARTITION.match(v) and _not_after(v, today) for v in values)


def _partition(kept: dict[str, str], keys: list[str], today: date) -> tuple[str, ...] | None:
    """The partition kept over `keys`, if it names each and is a date no later than today."""
    if not keys or any(k not in kept for k in keys):
        return None
    found = tuple(kept[k] for k in keys)
    return found if _dated_tuple(found, today) else None


def _newer_day(before: str | None, now: str | None, today: date) -> str | None:
    """The newer of two newest days, of the ones no later than today."""
    days = [d for d in (before, now) if d and _not_after(d, today)]
    return max(days, key=lambda d: re.sub(r"\D", "", d)) if days else None


def _newer_partition(
    before: dict[str, str] | None, now: dict[str, str] | None, today: date
) -> dict[str, str] | None:
    """The newer of two newest partitions over the same keys, of the ones that are dated
    no later than today; a partition over other keys (a table analysed again) is now's."""
    keys = list(now or before or {})
    kept = [p for p in (before, now) if p and list(p) == keys and _partition(p, keys, today)]
    return max(kept, key=lambda p: _order(list(p.values()))) if kept else None


def _kept_earliest(
    before: dict[str, str] | None, now: dict[str, str] | None, today: date
) -> dict[str, str] | None:
    """The oldest partition to keep: now's, when it was measured dated no later than
    today (it moves either way: old partitions expire, older ones are loaded), else the
    one measured before."""
    for found in (now, before):
        if found and _partition(found, list(found), today):
            return found
    return None


class NewestData(ScopedSql):
    """QuestionRunner's newest-data measuring (newest_data): mixed into the runner."""

    # What it reads of the runner it is mixed into, besides its SQL runners (ScopedSql).
    version: int | None

    def _newest_due(self, entry: dict[str, Any] | None, version: int) -> bool:
        if (
            getattr(self.artifacts, "newest_frozen", False)
            and entry
            and entry.get("version") == version
            and not entry.get("failed")
        ):
            return False
        return _due(entry, version)

    def pin(self, project_id: str, snapshot: KnowledgeSnapshot, today: date | None = None) -> Pins:
        """What a question asked now reads besides its spec and the knowledge: the day
        (`today`, or today where the users are) and each table's newest data, measured
        as a question measures them; with `today` given (an evaluation's case asked on
        that day), none later than it. Given to `ask`, they are what it reads."""
        newest = self._newest(project_id, snapshot)
        frozen_day = getattr(self.artifacts, "measurement_day", None)
        if getattr(self.artifacts, "newest_frozen", False) and frozen_day is not None:
            seen = _measured_as_of(snapshot, newest, frozen_day)
        else:
            seen = _with_newest(snapshot, newest)
        if today is not None and frozen_day is None:
            # Asked on that calendar day: data availability is bounded by it too.
            # A newer load cannot move yesterday or change the evaluator's time context.
            seen = _as_of(seen, today)
        return Pins(
            today=today or local_time.now().astimezone(LOCAL_ZONE).date(),
            tables={
                t.id: TablePin(
                    latest_partition=(
                        None
                        if seen._data_availability.get(t.id, {}).get("state")
                        in {"empty", "unknown"}
                        else t.latest_partition
                    ),
                    newest_date=t.newest_date,
                    earliest_date=t.earliest_date,
                    too_large=newest.get(t.id, {}).get("too_large"),
                    unsized=bool(newest.get(t.id, {}).get("unsized")),
                    availability=typed_cast(
                        Availability, seen._data_availability.get(t.id, {}).get("state", "unknown")
                    ),
                    availability_as_of=frozen_day,
                )
                for t in seen.tables
            },
        )

    def with_newest(self, project_id: str, snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
        """`snapshot` with each table's newest data as it is now: a dated table's newest
        partition, another's newest day, measured at most once an hour (NEWEST_TTL) and
        kept beside the project. Only a date no later than today is the newest, and it
        never moves back: not to the one analysed, nor to one older than kept. A dated
        table's oldest partition is read in the same query, as it is now."""
        return _with_newest(snapshot, self._newest(project_id, snapshot))

    def _newest_key(self, project_id: str) -> str:
        # Another version's is kept beside it: the active version's is not measured again
        # for it, nor its tables measured with the active version's.
        return (
            f"projects/{project_id}/knowledge/newest.json"
            if self.version is None
            else f"{version_prefix(project_id, self.version)}/newest.json"
        )

    def _kept_newest(self, project_id: str) -> dict[str, dict[str, Any]]:
        """table -> what was last measured newest of it, as kept, measuring nothing."""
        with contextlib.suppress(Exception):  # not measured yet
            kept: dict[str, dict[str, Any]] = json.loads(
                self.artifacts.get_json(self._newest_key(project_id))
            )["tables"]
            return kept
        return {}

    def _measure_on_demand(
        self, project_id: str, snapshot: KnowledgeSnapshot, kept: dict[str, dict[str, Any]]
    ) -> Callable[[KnowledgeSnapshot], dict[str, dict[str, Any]]] | None:
        """A request-local refresh. Merely planning or asking a choice starts no SQL.

        ``kept`` accumulates measurements for answer notes without triggering another
        refresh. Later plans can add dependencies; ones already read are reused.
        The caller retains the complete execution knowledge, passing a subset here
        only when its dependency set is known.
        """
        if not any(self._newest_due(kept.get(t.id), snapshot.version) for t in snapshot.tables):
            return None
        allowed = {t.id for t in snapshot.tables}
        measured = {
            t.id for t in snapshot.tables if not self._newest_due(kept.get(t.id), snapshot.version)
        }

        def read(over: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
            needed = [t for t in over.tables if t.id in allowed and t.id not in measured]
            if not needed:
                return kept
            selected = over.model_copy(update={"tables": needed})
            try:
                from core.query.execution_trace import span

                with span("data.clock", tables=len(needed)):
                    found = self._newest(project_id, selected)
                # An aggregate cache may contain other requests' scopes or versions.
                # Only the requested, authorized tables update this request's view.
                for table in needed:
                    if table.id in found:
                        kept[table.id] = found[table.id]
            except Exception:
                log.warning("newest data of project %s not measured", project_id, exc_info=True)
            measured.update(t.id for t in needed)
            return kept

        return read

    def _newest(self, project_id: str, snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
        """table -> what was measured newest of it, for the tables of `snapshot` (the ones
        its question may read), each measured again once stale: by one question at a
        time, the others reading what it measured."""
        key = self._newest_key(project_id)

        def stored() -> dict[str, dict[str, Any]]:
            return self._kept_newest(project_id)

        kept = stored()
        if not any(self._newest_due(kept.get(t.id), snapshot.version) for t in snapshot.tables):
            return kept
        with _measuring(project_id):
            kept = stored()  # measured while this question waited
            due = {
                t.id for t in snapshot.tables if self._newest_due(kept.get(t.id), snapshot.version)
            }
            if not due:
                return kept
            # What profiling each table scanned, as kept for this version of the knowledge.
            profiled = {
                t: e["profiled"]["bytes"]
                for t, e in kept.items()
                if t in due and e.get("profiled", {}).get("version") == snapshot.version
            }
            try:
                measured = self._measure_newest(project_id, due, profiled)
            except Exception:
                log.warning("newest data of project %s not measured", project_id, exc_info=True)
                measured = {t: {"failed": True} for t in due}
            now = local_time.now()
            today = now.astimezone(LOCAL_ZONE).date()
            kept = dict(kept)
            for table in due:
                before, got = kept.get(table, {}), measured.get(table, {})
                entry: dict[str, Any] = {
                    "version": snapshot.version,
                    "measured_at": now.isoformat(),
                    **{
                        k: got[k]
                        for k in ("failed", "scanned_bytes", "too_large", "unsized")
                        if k in got
                    },
                }
                if "profiled_bytes" in got:
                    entry["profiled"] = {
                        "version": snapshot.version,
                        "bytes": got["profiled_bytes"],
                    }
                if day := _newer_day(before.get("date"), got.get("date"), today):
                    entry["date"] = day
                if found := _newer_partition(before.get("partition"), got.get("partition"), today):
                    entry["partition"] = found
                if oldest := _kept_earliest(before.get("earliest"), got.get("earliest"), today):
                    entry["earliest"] = oldest
                # The oldest day: now's, as the oldest partition (it moves either way).
                if first := got.get("earliest_date") or before.get("earliest_date"):
                    entry["earliest_date"] = first
                kept[table] = entry
            if getattr(self.artifacts, "newest_frozen", False):
                # A persisted run clock is a correctness boundary, not a best-effort cache.
                self.artifacts.put_json(key, json.dumps({"tables": kept}))
            else:
                with contextlib.suppress(Exception):  # measured again next time
                    self.artifacts.put_json(key, json.dumps({"tables": kept}))
            return kept

    def _measure_newest(
        self, project_id: str, only: set[str], profiled: dict[str, int | None]
    ) -> dict[str, dict[str, Any]]:
        """table -> the newest data of each table in `only`: its `partition` or `date`, the
        bytes that scanned, or `failed`. A table with no dated partition is scanned only
        when profiling it scanned no more than NEWEST_DAY_MAX_SCAN (`profiled_bytes`, read
        from its profile unless `profiled` holds it): else `too_large`, or `unsized`
        when no profile says."""
        whole = self.snapshot(project_id)
        run = self.sql_runner(project_id, whole)
        now_day = local_time.now().astimezone(LOCAL_ZONE).date()
        today = min(getattr(self.artifacts, "measurement_day", None) or now_day, now_day)

        def newest_partition(table: TableKnowledge) -> dict[str, Any]:
            # The newest and the oldest partition the table has now, read from its
            # metadata (the partitions table) in one query: each dated partition ranked
            # by the time it names both ways, the first of either kept. A query the
            # system writes itself, not a person's.
            source = self.sources.get(project_id, table.source_id)
            keys = _dated_keys(table)
            if not keys or source is None:
                return {}
            values = [cast(col(None, k), "VARCHAR") for k in keys]
            digits = [fragment("regexp_replace(:v, '[^0-9]', '')", v=v) for v in values]
            dated = [
                fragment(
                    "regexp_like(:v, :format) AND substr(:d, 1, 8) <= :today",
                    v=v,
                    d=d,
                    format=string(_DATED),
                    today=string(today.strftime("%Y%m%d")),
                )
                for v, d in zip(values, digits, strict=True)
            ]

            def ranked(desc: bool) -> exp.Expr:
                order = [exp.Ordered(this=d.copy(), desc=desc) for d in digits]
                return exp.Window(this=exp.RowNumber(), order=exp.Order(expressions=order))

            partitions = (
                exp.select(
                    *(exp.alias_(v, k, quoted=True) for v, k in zip(values, keys, strict=True)),
                    exp.alias_(ranked(True), _NEWEST_RANK, quoted=True),
                    exp.alias_(ranked(False), _OLDEST_RANK, quoted=True),
                )
                .from_(table_ref(table.database, f"{table.name}$partitions"))
                .where(all_of(dated))
            )
            first: list[exp.Expr] = [
                exp.EQ(this=col(None, r), expression=exp.Literal.number(1)) for r in _RANKS
            ]
            sql = render(
                exp.select(*(col(None, k) for k in keys))
                .from_(subquery(partitions, "p"))
                .where(any_of(first))
            )
            try:
                # Every partition's rank is read: a cut result would name a wrong newest.
                result = every_row(self.query_factory(source, lambda _: None))(sql)
            except Exception as error:
                log.warning(
                    "newest partition of %s not measured (an Iceberg table's $partitions "
                    "holds its keys in a row, not as columns): %s",
                    table.id,
                    error,
                )
                return {"failed": True}
            log.info(
                "newest partition of %s measured: %d bytes scanned", table.id, result.scanned_bytes
            )
            found = [
                tuple(str(v) for v in row)
                for row in result.rows
                if len(row) == len(keys) and all(v is not None for v in row)
            ]
            dated_rows = [r for r in found if _dated_tuple(r, today)]
            newest = max(dated_rows, key=_order, default=None)
            oldest = min(dated_rows, key=_order, default=None)
            return {
                "scanned_bytes": result.scanned_bytes,
                **({"partition": dict(zip(keys, newest, strict=True))} if newest else {}),
                **({"earliest": dict(zip(keys, oldest, strict=True))} if oldest else {}),
            }

        def newest_day(table: TableKnowledge) -> dict[str, Any]:
            from core.knowledge.days import clock_column

            column = clock_column(whole.metrics, table)
            if column is None:
                return {}
            size = (
                profiled[table.id] if table.id in profiled else self._profiled_bytes(whole, table)
            )
            if size is None:
                log.info("newest day of %s not measured: no profile says its size", table.id)
                return {"unsized": True, "profiled_bytes": None}
            if size > NEWEST_DAY_MAX_SCAN:
                log.info(
                    "newest day of %s not measured: its profile scanned %d bytes", table.id, size
                )
                return {"too_large": size, "profiled_bytes": size}
            day = as_day(table, column, col(None, column))
            by_then = exp.If(
                this=exp.LTE(this=day.copy(), expression=cast(string(today.isoformat()), "DATE")),
                true=day.copy(),
            )
            latest = exp.cast(exp.Max(this=by_then), "VARCHAR", dialect="trino")
            # Its oldest in the same read: where the data's cover begins (§2.3).
            oldest = exp.cast(exp.Min(this=by_then.copy()), "VARCHAR", dialect="trino")
            # Its rows read as a day at all, whenever: none is a column no day is read from
            # (a year written as 2016), not a table empty by then.
            dated = exp.Count(this=day.copy())
            sql = render(
                exp.select(
                    exp.alias_(latest, "newest"),
                    exp.alias_(oldest, "earliest"),
                    exp.alias_(dated, "dated"),
                ).from_(table_ref(table.database, table.name))
            )
            try:
                result = run(table.id, sql, measure_data_clock=True)
            except Exception as error:
                log.warning("newest day of %s not measured: %s", table.id, error)
                return {"failed": True}
            log.info("newest day of %s measured: %d bytes scanned", table.id, result.scanned_bytes)
            row = result.rows[0] if result.rows else []
            found = row[0] if row else None
            first = row[1] if len(row) > 1 else None
            if len(row) > 2 and str(row[2]) == "0":
                log.info(
                    "newest day of %s not measured: no row of %s reads as a day", table.id, column
                )
                return {}
            return {
                "scanned_bytes": result.scanned_bytes,
                "profiled_bytes": size,
                **({"date": found} if found else {}),
                **({"earliest_date": first} if first else {}),
            }

        def newest(table: TableKnowledge) -> tuple[str, dict[str, Any]]:
            return table.id, newest_partition(table) if table.latest_partition else newest_day(
                table
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(pool.map(newest, [t for t in whole.tables if t.id in only]))

    def _profiled_bytes(self, snapshot: KnowledgeSnapshot, table: TableKnowledge) -> int | None:
        """What profiling `table` scanned: every column it could read, so at least what
        reading one of them again costs. None: no profile of it is kept."""
        for run in snapshot.analysis_runs:
            key = profile_path(
                snapshot.project_id, table.source_id, run, table.database, table.name
            )
            with contextlib.suppress(Exception):  # another source's run
                profile = json.loads(self.artifacts.get_json(key))
                # A profile that failed read nothing of the table: it says no size.
                if profile.get("status") in {"profiled", "partial"}:
                    return int(profile["scanned_bytes"])
                return None
        return None
