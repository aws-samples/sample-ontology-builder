"""One immutable snapshot of a project's knowledge.

The query engine reads it as JSON; the same content is published as RDF (SKOS
concepts, an R2RML mapping, metric definitions) for the graph and for Ontop.
"""

import logging
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from core.analysis.interpret import (
    Aggregation,
    ColumnRole,
    EmptyMeaning,
    Filter,
    Outcomes,
    TableRole,
    TimeSense,
)
from core.analysis.json_text import JsonField, read_apart, written_apart
from core.analysis.profile import ValueFill
from core.analysis.time_character import TimeCharacter
from core.knowledge.identifiers import IdentifierFormat
from core.knowledge.reference_reviews import ReferenceCase, ReferenceReview
from core.languages import LANGUAGE_NAMES as LANGUAGE_NAMES
from core.languages import LANGUAGES as LANGUAGES
from core.languages import Language as Language
from core.query.join_contract import JoinVerification
from core.sources.value_semantics import Meaning as ValueMeaning
from core.sources.value_semantics import (
    ValueDecision,
    ValueObservation,
    ValueResolution,
)

# Highest knowledge schema this reader understands. Semantic fields raise this floor
# so a rollback cannot silently reinterpret their meaning.
SNAPSHOT_SCHEMA = 4
# The reader must reach production before the separate identifier migration writer.
WRITE_SNAPSHOT_SCHEMA = 4


log = logging.getLogger(__name__)

# The validation context of knowledge read back from where it is kept.
STORED = {"stored": True}
# The validation context of a model's (an LLM's) answer.
MODEL = {"model": True}


class Persisted(BaseModel):
    """Stored knowledge. A field this release does not know (written by a newer one) is
    kept as it was, read and written back: a rollback loses nothing.

    Only what is read back from storage (validated with context=STORED) may carry such a
    field. A model's answer (context=MODEL) naming one is read without it, and the field
    logged: the model's stray key is not the answer. Anything else (a request) naming one
    is refused, and the API's schema admits none."""

    model_config = ConfigDict(extra="allow", json_schema_extra={"additionalProperties": False})

    @model_validator(mode="after")
    def _known_unless_stored(self, info: ValidationInfo) -> Persisted:
        extra = sorted(self.model_extra or {})
        context = info.context or {}
        if not extra or context.get("stored"):
            return self
        if not context.get("model"):
            raise ValueError(f"알 수 없는 필드입니다: {', '.join(extra)}")
        log.warning("model answer: %s dropped unknown fields %s", type(self).__name__, extra)
        self.__pydantic_extra__ = {}
        self.__pydantic_fields_set__.difference_update(extra)
        return self


class TextForm(Persisted):
    """An item's words in a language other than its knowledge's base one: its label, its
    description (a term's meaning) and its synonyms there. Only the words: what the item
    is (its id, its columns, a metric's computation) is the item's, once, in every
    language. Kept under the language on the item's `i18n` (knowledge/forms.py).

    `origin`: written by the model from the base words (generated) or by a person
    (edited). `basis`: the digest of the base words it was written for (forms.basis): a
    generated form whose item's words changed since is dropped, to be written again; an
    edited one is kept, `needs_review` set, for its person to read again. No generation
    writes over an edited form."""

    label: str = ""
    description: str = ""
    synonyms: list[str] = []
    origin: Literal["generated", "edited"]
    basis: str
    needs_review: bool = False


class ValueDynamics(Persisted):
    """What holding one value of a code column of a daily snapshot is, measured over its
    newest consecutive days (knowledge/dynamics.py): of the entities holding it on a day,
    the share that held it the day before. `sticky`: a state held on (a churned user stays
    churned; Wilson's lower bound at least STICKY); `transition`: a day's change (a return,
    held the one day; the upper bound at most TRANSITION); `mixed` between; `unknown`:
    too few days, or none holding it."""

    kind: Literal["sticky", "transition", "mixed", "unknown"]
    held_share: float | None = None
    # Consecutive day pairs with someone holding it.
    pairs: int = 0


class ValueLabel(Persisted):
    """What one value of a column means, as an approved source context's code table says
    it (source_context.code_table), or the code list of the column's catalog comment
    (sources.comment_codes): its meaning, the label a screen shows for it, and the
    category the table puts it in. Additive: a release that does not know it reads the
    column without it, as before, and keeps it as it was."""

    meaning: str = ""
    display: str = ""
    category: str = ""
    # The project term the label was read from, when the value is that term's word (the
    # code a term defines: knowledge/term_labels.py), derived again at every publish; ""
    # for a code table's, a comment's or a person's label, which a derived one never
    # replaces.
    term: str = Field(default="", exclude_if=lambda value: not value)


class ColumnKnowledge(Persisted):
    # Measured JSON fields whose descriptions come from this question's pinned source
    # revision, catalog or published edit. Never persisted or shared between questions.
    _field_descriptions: dict[str, tuple[str, str]] = PrivateAttr(default_factory=dict)
    # What each value of a JSON field means, as the documents say it, by field name
    # (document_definitions.with_document_labels). Never persisted or shared either.
    _field_labels: dict[str, dict[str, ValueLabel]] = PrivateAttr(default_factory=dict)
    name: str
    type: str
    label: str = ""
    description: str = ""
    source_description: str = ""
    role: ColumnRole = "other"
    synonyms: list[str] = []
    unit: str | None = None
    # A time column's moment as the analysis read it (interpret.TimeSense): when the
    # recorded thing happened, the entity's last activity, or the row's own bookkeeping
    # (written, changed, loaded: never a business date). None: not said.
    time_sense: TimeSense | None = None
    # The values marking an operation's success or failure, by operation, as the analysis
    # read the values and their labels (interpret.Outcomes). Empty: none said.
    outcomes: list[Outcomes] = Field(default_factory=list, exclude_if=lambda v: not v)
    # What the rows where it is empty are, as the analysis read the evidence ("취소된
    # 항공편" of a missing departure): a count of its own (knowledge/null_meanings.py).
    empty_means: EmptyMeaning | None = None
    # What each value its source description assigns means (a code, or no value at all),
    # as the analysis read the assignment (interpret.SourceValue), by value.
    source_value_meanings: dict[str, ValueMeaning] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    # The value written instead of NULL ("no value"), as a person confirmed it.
    no_value_marker: str | None = None
    # One the analysis measured on the profile sample (analysis/profile.no_value_marker)
    # and the share of sampled non-null values holding it: a proposal, applied only once
    # a person confirms it (edit.ColumnUpdate.no_value_marker).
    proposed_no_value_marker: str | None = None
    proposed_no_value_share: float | None = None
    # The analysis run that proposed it.
    proposed_no_value_marker_by: str | None = None
    # Markers a person declined: no later analysis proposes them again.
    declined_no_value_markers: list[str] = []
    value_observations: list[ValueObservation] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    value_decisions: list[ValueDecision] = Field(default_factory=list, exclude_if=lambda v: not v)
    value_resolutions: list[ValueResolution] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    value_review_required: bool = False
    # The groups its marker holds the rows of, measured (knowledge/row_identity.py): grouping
    # column -> its values where the marker is nearly every row's (a group whose rows
    # leave this column empty).
    no_value_groups: dict[str, list[str]] = {}
    partition_key: bool = False
    # A code column: the values it holds and their names come from this domain.
    code_domain: str | None = None
    # Rows holding this value are left out of every figure from the table (a flag for
    # excluded or test users). `excluded_rows`: how many the newest partition holds.
    excludes_rows_when: str | None = None
    excluded_rows: int | None = None
    # An exclusion the analysis proposed but the checks did not apply (a reference table,
    # or too many rows to be a flag for exceptions); it waits for approval.
    proposed_exclusion: str | None = None
    # The analysis run that proposed it.
    proposed_exclusion_by: str | None = None
    # Values a person declined to exclude by: no later analysis proposes them again.
    declined_exclusions: list[str] = []
    # Whom the exclusion is about, as a person confirmed it: "entity" (a test account: the
    # rows referring to it are left out too) or "row" (a refund: only this table's rows).
    # None: not confirmed; knowledge/sql.rule_scope proposes one.
    exclusion_scope: Literal["entity", "row"] | None = None
    # Whom the analysis (the interpreting model) said the exclusion is about, and why: a
    # proposal shown for a person to confirm (edit.ExclusionSet.scope), never applied by
    # itself. The run that proposed it.
    proposed_exclusion_scope: Literal["entity", "row"] | None = None
    proposed_exclusion_scope_reason: str | None = None
    proposed_exclusion_scope_by: str | None = None
    # Values seen in the profile sample, most frequent first, for a column with few of
    # them. Lets a question's words ("모바일") meet the stored values ("MOBILE").
    values: list[str] = []
    # The share of the rows its analysis sampled, of the newest partition where there are any,
    # that hold no value here (analysis/profile.empty_share): 0, a value on every one of them.
    # None: not measured (knowledge from before, a column the profile cannot read).
    empty_share: float | None = Field(default=None, exclude_if=lambda v: v is None)
    # A code's: the columns of its table the rows of each of its values leave empty and never
    # do, by value, counted over the newest partition (analysis/value_fills.py). What tells
    # apart values nobody said the meaning of; never what one of them means.
    value_fills: dict[str, ValueFill] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # Each value's label, by value, where an approved source context's code table or the
    # catalog comment's code list gives it (ValueLabel): what a question saying the
    # meaning or the screen label means.
    value_labels: dict[str, ValueLabel] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # Each value's dynamics, measured on a daily snapshot's code column: whether holding
    # it is a state held on or a day's change (ValueDynamics). Empty: not measured.
    value_dynamics: dict[str, ValueDynamics] = {}
    # Whether the column is a lifecycle (its states entered by events), as a person said
    # it (edit.ColumnUpdate.lifecycle); None: as measured (dynamics.lifecycle).
    lifecycle: bool | None = None
    # Its words in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}
    # A text column holding JSON objects: their fields, as the profile sample showed them
    # (core.analysis.json_text), each read in SQL by json_text.field_expr over the column.
    # Those whose path steps beyond keys are written apart (json_text.written_apart), where
    # a release reading keys only keeps them as they were (Persisted).
    json_fields: list[JsonField] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Whether its objects were read for fields beyond keys too (a list's positions, a text
    # read as JSON): an analysis's since they are, or knoria_ops json-fields'. False:
    # knowledge from before, its fields keys only until they are read.
    json_beyond_keys_read: bool = Field(default=False, exclude_if=lambda v: not v)

    @model_validator(mode="before")
    @classmethod
    def _fields_read_apart(cls, data: Any) -> Any:
        return read_apart(data, "json_fields")

    # No return type: the schema stays the model's own.
    @model_serializer(mode="wrap")
    def _fields_written_apart(self, handler: SerializerFunctionWrapHandler):
        return written_apart(handler(self), "json_fields")


# A column's scope proposal, settled: what a decision on its exclusion clears.
NO_SCOPE_PROPOSAL = {
    "proposed_exclusion_scope": None,
    "proposed_exclusion_scope_reason": None,
    "proposed_exclusion_scope_by": None,
}


class PartitionLag(Persisted):
    """How far a date of a table's rows is from the dated partition they sit in:
    date(column) - partition day, from `min_days` to `max_days`, measured exactly over
    the partitions `first` to `last` (the newest ones, at analysis) on `rows` rows. A
    row arriving later than that window can be further away; it is measured again at
    every analysis. A period on the column reads the partitions it can be in."""

    min_days: int
    max_days: int
    first: str
    last: str
    rows: int


class ScopeValue(Persisted):
    """What a table's rows are of, measured: a value of another table's code column whose
    entities it holds (a game's user master and the game code its users' payments
    carry), its containment (the share of that value's entities this table holds), the
    margin over the next table of its family, and the entities it was measured on
    (knowledge/discriminator.py)."""

    table: str
    column: str
    value: str
    containment: float
    margin: float
    entities: int


class FloorSample(Persisted):
    """One measured read of one table alone, estimated by its columns: what it scanned
    over what its estimate said (knowledge/scan_floor.py)."""

    sql_digest: str
    kind: str
    ratio: float
    # Where it was read: an analysis run's id, or an answer's ("answer:<question id>").
    seen: str
    # The knowledge version it was measured under; its samples go when that version is
    # discarded for a defect of its measurements (scan_floor.py).
    version: int | None = None
    # The table's file layout when it was read; a sample of another layout is dropped.
    layout: str | None = None


class ScanFloorProposal(Persisted):
    """A table's scan floor as an analysis's own reads measure it (knowledge/scan_floor.py):
    the least scanned / estimated ratio over its reads of it alone, each estimated by its
    columns' bytes, one sample per distinct SQL. Proposed only: scan_floor, which refuses,
    is not set from it until the samples are read and ruled on."""

    # The least ratio, where the samples are enough (MIN_SQL distinct SQL texts of
    # MIN_SHAPES kinds of read at least); None where they are not: unvalidated.
    floor: float | None
    samples: int
    shapes: list[str]
    # The spread of the ratios: the least and the most.
    low: float
    high: float
    run: str


class RowIdentity(Persisted):
    """Who a row of the table is: `column`, except on the rows where it holds its no-value
    `marker`, where `instead` (another identifier of the same thing) says it: measured
    (knowledge/row_identity.py), the groups it was measured on said. A count or a breakdown of
    `column` reads the two together (row_identity.person_key). In the view of a person who may not
    see that identifier, `instead` is empty (row_identity.withheld)."""

    column: str
    marker: str
    instead: str
    groups: dict[str, list[str]] = {}


class GeoColumns(Persisted):
    """A table's one pair of coordinate columns, degrees of WGS 84 (SRID 4326): where each
    row is, for a relation realized as a distance (RelationRealization). Found by the
    analysis (analysis/geo.py) from what the model read the columns as and their values'
    ranges, only when the table holds exactly one such pair."""

    lat: str
    lng: str


class TableKnowledge(Persisted):
    # A whole-table measurement cannot establish the newest month of a restricted view.
    _month_clock_hidden: bool = PrivateAttr(default=False)
    id: str  # database.table
    source_id: str
    source_name: str = Field(default="", exclude_if=lambda value: not value)
    database: str
    name: str
    label: str = ""
    description: str = ""
    role: TableRole = "other"
    grain: str = ""
    grain_columns: list[str] = []
    # What its rows are in time (analysis/time_character.py): one per occurrence (event),
    # one per entity with its latest values (current_state), a snapshot per date
    # (periodic). None: not decided (knowledge analysed before it was, or not one of them).
    time_character: TimeCharacter | None = Field(default=None, exclude_if=lambda v: v is None)
    # Pinned in queries unless a question names a period: the newest value.
    temporal_partition_keys: list[str] = []
    latest_partition: dict[str, str] = {}
    # The oldest dated partition, over the same keys as latest_partition: the table's
    # partition range at analysis, measured again (as the newest is) when its questions
    # are read. Empty: not known. A period before it is not covered by the table's data.
    earliest_partition: dict[str, str] = {}
    # Rows in the newest partition (or the table), as profiled.
    rows: int | None = None
    # Bytes of one partition of the first dated key (every part under it), the largest of
    # the newest ones (an upper bound); of the whole table when it has no dated partition. Read from
    # metadata as profiled (analysis/size.py), for the cost of a plan. None: not measured.
    partition_bytes: int | None = None
    # How its files are written (the catalog's storage descriptor: "parquet", "orc",
    # "text", ...), and for a columnar one each column's compressed bytes in one partition,
    # read from the footers of sampled files: what a query reading those columns scans.
    # Empty: not measured; partition_bytes is then an upper bound.
    storage_format: str | None = None
    column_bytes: dict[str, int] = {}
    # The least ratio of what Athena scanned (DataScannedInBytes) to the column_bytes
    # estimate, over this table's logged answers (the analysis's validation): a columnar
    # format's row-group statistics let a pushed-down condition skip what the estimate
    # counts, so only the estimate times this floor is a bound a question may be refused by.
    # None: not validated; the estimate refuses nothing.
    scan_floor: float | None = None
    # What the latest analysis's reads measure the floor at, apart from it: nothing
    # refuses by a proposal (re-derived each version).
    scan_floor_proposal: ScanFloorProposal | None = None
    # The samples it is read from, pooled over the versions (knowledge/scan_floor.py), and
    # the layout of the files they were read under (analysis/size.file_layout).
    scan_floor_samples: list[FloorSample] = []
    file_layout: str | None = None
    # What a table of no partitions holds, as profiled: a digest of its files' names and
    # contents (adapters/warehouse/size.files_digest). Two alike hold the same rows. "" where
    # it is not known (a dated table, one of no files, one of more than are listed at once).
    files_digest: str = Field(default="", exclude_if=lambda v: not v)
    # A table with no dated partition: its time column's newest day, measured when its
    # questions are read (not kept in the knowledge), for "last month" to mean its own.
    newest_date: str | None = None
    # The oldest day its time column holds, read with its newest (a table with no dated
    # partition): where the data's cover begins, for a calendar of its periods (§2.3).
    # None: not measured (knowledge from before this was, or a table too large to read).
    earliest_date: str | None = None
    columns: list[ColumnKnowledge]
    proposed_row_identities: list[RowIdentity] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    # What identifies one row: the grain plus the temporal partition keys. It names the
    # row in RDF, so it must be unique; `key_verified` says it was counted to be.
    key_columns: list[str] = []
    key_verified: bool = False
    # Other column sets counted unique within the newest partition: the columns the
    # analysis said identify a concept, when they are not the key (knowledge/concepts.py),
    # and the identifiers its metrics count, counted in the key's read (verify.counted_ids).
    unique_sets: list[list[str]] = []
    # Column sets the analysis counted, in the same reads, and found to hold not one value a
    # row (a value repeated or missing): measured, so what an earlier version counted unique
    # of them is not held over the count (merge._held_unique_sets), nor read as one a row.
    counted_not_unique: list[list[str]] = Field(default_factory=list, exclude_if=lambda v: not v)
    # A key column -> the column naming each of its values (a country code -> the country's
    # name), measured on the profile: text as varied as the keys (assemble.label_column).
    names: dict[str, str] = {}
    # Repeated readable names the analysis assigned to its own row key. A current
    # ordinary document must independently name the entity before a question uses one.
    repeated_names: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    _name_declarations: dict[str, tuple[str, str, str]] = PrivateAttr(default_factory=dict)
    # A visible ordinary document declares which row a displayed foreign key refers to.
    # column -> (join id, row entity, literal declaration, edition and segment).
    _display_references: dict[str, tuple[str, str, str, str]] = PrivateAttr(default_factory=dict)
    # A date column -> its measured distance from the dated partition (analysis/lag.py).
    partition_lag: dict[str, PartitionLag] = {}
    # The code values of other tables its rows are of, as measured for its family (tables
    # alike in structure, one per game): a term or condition naming the value picks it.
    scope_values: list[ScopeValue] = []
    # Who its rows are where an identifier column is empty by group (knowledge/row_identity.py).
    row_identities: list[RowIdentity] = []
    # What the last analysis could not count because the engine turned its query away
    # (athena QueryFailed.transient), each by why: "key", "unique_sets",
    # "partition_lag", "exclusion:<column>", "join:<join id>" (a join from this table).
    # Each holds the previous version's finding
    # (verify.carry_unverified) until the next analysis counts it.
    unverified: dict[str, str] = {}
    # Its words in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}
    # Where each row is (GeoColumns): its one pair of coordinate columns. Additive: a
    # release that does not know it reads the table without it.
    geo: GeoColumns | None = Field(default=None, exclude_if=lambda v: v is None)


class SharedAxis(Persisted):
    """Two columns of different tables holding the same values with no key between them
    (a campaign's channel, a player's acquisition channel): where the figures of the two
    tables meet, a breakdown by one reads as the other. Measured on their values."""

    id: str
    table: str  # database.table
    column: str
    other_table: str
    other_column: str
    shared: int  # values both hold
    overlap: float  # shared / the smaller side's values

    def side(self, table: str, column: str) -> tuple[str, str] | None:
        """The other column, when (table, column) is one of the two."""
        if (self.table, self.column) == (table, column):
            return self.other_table, self.other_column
        if (self.other_table, self.other_column) == (table, column):
            return self.table, self.column
        return None


class FamilyPartition(Persisted):
    """A family (labels.table_families: tables alike in structure) whose members hold
    disjoint parts of one population (region copies, a table a year, one a tenant), as
    measured (knowledge/partitions.py): the identity key `key` of every member, the
    distinct values each holds (`held`, by member) and how many of them two or more hold
    (`shared`). Kept where a person confirmed it (KnowledgeSnapshot.partitioned_families):
    a question naming no member then reads them all, combined (정의 표 family.combined).
    Measured by `run` (an analysis run, or an operator's measurement)."""

    # The family as table_families groups it, its table ids in order: what identifies it.
    members: list[str]
    key: str
    held: dict[str, int] = {}
    shared: int
    run: str = ""
    whole: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # A family the analysis confirmed as one table cut by time (time_partitions): each
    # member's first and last day on `ranged_by` (ISO dates), as measured over every row;
    # a question's period then reads only the members it overlaps (plan/combined.py).
    # Additive: a release before it reads every member.
    ranges: dict[str, list[str]] = Field(default_factory=dict, exclude_if=lambda v: not v)
    ranged_by: str = Field(default="", exclude_if=lambda v: not v)


class UnconfirmedPair(SharedAxis):
    """Two columns holding the same values that nothing else ties (link.UNCONFIRMED):
    two tables numbering their own rows, or a detail table and its entity; the values
    cannot say which. Neither a join nor an axis until the steward confirms it."""

    reason: str


class JoinKnowledge(Persisted):
    id: str
    child_table: str
    parent_table: str
    pairs: list[tuple[str, str]]  # (child column, parent column)
    parent_conditions: list[tuple[str, str]] = []  # (column, value)
    cardinality: Literal["N:1", "1:1"]
    inner_safe: bool
    verification: JoinVerification | None = Field(default=None, exclude_if=lambda v: v is None)
    # Share of child rows that found their parent, as measured.
    coverage: float | None = None
    # The parent key repeats nowhere in the whole parent, as measured (None: measured
    # before this was): what Ontop may be told is a key.
    parent_unique: bool | None = None
    # A parent key all but unique (link_relationships.near_unique): how many of its keys
    # are held by two rows, as measured; a row naming one is read twice, and a question
    # read through the join says so (join.parent_repeats). 0: none repeats, or not a
    # near key. Additive: a release that does not know it reads parent_unique false.
    parent_repeats: int = Field(default=0, exclude_if=lambda v: not v)
    # (child date column, parent date column): both tables are daily and a child row joins
    # its own day's parent row, as measured over recent days. None: the parent is joined
    # as it is on its newest day.
    aligned_on: tuple[str, str] | None = None
    aligned_coverage: float | None = None
    # Share of the child rows of a default filter's scope (query/default_filter.py) that
    # found their parent, or, of a scope held on the parent, of its parent rows some child
    # row reaches, as measured at publish, by scope (knowledge/scope_coverage.py
    # scope_key): a join the scope's rows never meet (0) is no path for its questions.
    # Additive: a release that does not know it keeps it and plans as before.
    scope_coverage: dict[str, float] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # Which table the child column refers to was read by a model from what the column is said
    # to be, its values bearing it out (knowledge/reference_readings.py): neither its name nor
    # its label says so, and no one stated it. Additive.
    by_reading: bool = Field(default=False, exclude_if=lambda v: not v)


class SameRows(Persisted):
    """Relationships from one table to another that reach one row: from every row of `table`,
    each of `paths` (its joins' ids, in order) reaches the same row of `other_table`, or none
    of them reaches one, as read over every row at publish (knowledge/same_rows.py). Which of
    them a question means changes nothing it counts, so it is read by one of them and not
    asked (query/plan/same_rows.py). Each path is named: a relationship found later is in
    none of them, and is asked about until it is read beside them."""

    table: str
    other_table: str
    # Of as many joins each, but for those a document's definition asks between.
    paths: list[list[str]]
    # What each of `paths` read, as its joins were then (plan/same_rows.reads): one whose join
    # was changed since under the same id is not the one that was read.
    read: list[str]
    # The rows of `table` compared, and those of them that reach a row of `other_table`. Both 0
    # where they are not told: of rows whoever asks may not see (query/firewall.py).
    rows: int
    met: int
    # What the tables on the paths held when they were read (same_rows.held), "" where
    # nothing says it: a later analysis that does not read them again keeps the fact only
    # where they hold the same.
    held: str = Field(default="", exclude_if=lambda v: not v)
    # The day they were read, which an answer read by one of them says: rows added since were
    # not. Additive: None of one read before the day was kept.
    read_on: date | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def all_met(self) -> bool:
        """Whether every row compared is known to reach one. Not where how many were is not
        told: that they are not is no sign that each does."""
        return 0 < self.rows == self.met

    def of_paths(self, stands: Callable[[list[str]], bool]) -> SameRows | None:
        """The fact as far as those of its paths that stand; None where they are no longer two."""
        kept = [(p, r) for p, r in zip(self.paths, self.read, strict=False) if stands(p)]
        if len(kept) < 2:
            return None
        paths, read = [p for p, _ in kept], [r for _, r in kept]
        return self.model_copy(update={"paths": paths, "read": read})


class CodeDomain(Persisted):
    id: str
    table: str
    code_column: str
    label_column: str | None
    conditions: list[tuple[str, str]] = []
    # Codes and their names, when the dictionary is small enough to carry.
    values: dict[str, str] = {}


class CodeSet(Persisted):
    """A named set of codes a dictionary table lists: its rows under one key (a group id,
    and the service it is of), each code a member on the days between the row's `valid`
    columns (its first and last), and the columns of other tables whose values are those
    codes, so a question may count the rows whose code is in it, or is not
    (knowledge/code_sets.py). Not a CodeDomain: that names each code of a column; this
    says which codes belong together."""

    id: str
    name: str
    table: str
    code_column: str
    key: list[tuple[str, str]]
    valid: tuple[str, str] | None = None
    codes: list[str]
    columns: list[str] = []


class ConceptBinding(Persisted):
    """Where a concept appears: columns of a table that hold one instance's key."""

    table: str
    # In the order of the concept's key, so the same instance gets the same IRI.
    columns: list[str]
    # The table's rows are the instances (one row per instance at a time), not mentions.
    identity: bool = False
    # The measured join this reference was found through; None: the analysis said so.
    join: str | None = None
    coverage: float | None = None
    # False: its key has another shape than the concept's, so it cannot name the same
    # instance; kept to be seen and corrected, left out of the graph and the mapping.
    aligned: bool = True
    # Issuer scope in scoped-v1. A verified reference uses its target's scope;
    # equal names or joins never merge independently owned identity bindings.
    identity_scope: str = Field(default="", exclude_if=lambda value: not value)


class RoleBinding(Persisted):
    """A column holding what a concept is in one service's table, by role, not by
    identity: an error code of each service's error log, each service's result of
    applying a configuration (knowledge/concept_roles.py). Values of two role bindings may
    differ (one service's 502 is not another's 502), so a role binding is no reference:
    no instance IRI, no join. Derived again at every publish."""

    table: str
    column: str
    # The service or group term holding the table (service_choice's), "" when none does.
    service: str = ""
    # Its values marking the success and the failure of one operation, where the data or
    # the catalog identify both (analysis/outcomes.py): a result-status column.
    success: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    failure: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)


class Concept(Persisted):
    name: str
    label: str
    synonyms: list[str] = []
    description: str = ""
    # Where it was first defined when not by the analysis of a database:
    # `document:{id}` for a type a document introduced, approved by a person.
    source: str = ""
    # table.column references the analysis (or a person) said point at an instance.
    identifiers: list[str] = []
    # Derived from the identifiers and what was measured (knowledge/concepts.py).
    bindings: list[ConceptBinding] = []
    key_size: int = 1
    problems: list[str] = []
    # Columns of one role across services' tables (knowledge/concept_roles.py). Additive:
    # a release that does not know it reads the concept without it.
    role_bindings: list[RoleBinding] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Its words in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}
    # And each of its unknowns', by that unknown's words, then language: a description
    # alone (forms.py, kind "unknown"), written for those words (its basis). Additive: a
    # release that does not know it keeps it.
    unknown_forms: dict[str, dict[str, TextForm]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    # The business meaning it is one of (Meaning, knowledge/meanings.py): a person linked
    # it, with evidence and scope. Additive: a release that does not know it keeps it.
    meaning_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # The broader concepts it is a kind of (rdfs:subClassOf): a device record is a kind of
    # 단말, a JME license of 라이선스. A person's (or an approved proposal's), never the
    # analysis's; acyclic (edit.py). Additive: a release that does not know it keeps it.
    broader: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class ConceptRelation(Persisted):
    """Each instance of `subject` has one `object`, through columns of a table whose
    rows are the subject's instances (a character's user, a user's first country)."""

    id: str
    subject: str
    object: str
    table: str
    columns: list[str]
    label: str = ""
    join: str | None = None
    coverage: float | None = None
    object_scope: str = Field(default="", exclude_if=lambda value: not value)
    # Its label in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}


class MetricComputation(Persisted):
    """What a metric computes, the part a re-analysis compares: a metric's identity."""

    aggregation: Aggregation
    target_column: str | None
    filters: list[Filter] = []
    time_column: str | None
    # A ratio: this value over another metric of the same table (ARPPU = 매출 / 결제 유저).
    divide_by: str | None = None


class MetricAnalysisObservation(Persisted):
    """A successful analysis's reading of a metric (merge.merge_source), kept beside the
    knowledge, never in a version (application.knowledge.metric_readings).

    Keys describe the computation under the merged version's table and denominator
    evidence, rather than metric names. Empty proposal_key is a receipt: the analysis did
    not find an acceptable different definition. A differing definition waits for two
    distinct consecutive readings; another source's or an unread table's analysis does
    not advance them. Readings of a version never activated are no evidence for the
    next merge, which reads those of the active version's lineage alone.
    """

    run_id: str
    basis_key: str
    proposal_key: str = ""
    confirmations: list[str] = []


class RelationParameter(Persisted):
    """The value a relation holds when it is used ("근처": a distance in metres): its name,
    its unit, and the value a person set as its default, offered (never applied unasked)
    wherever the relation is used (docs/engineering/architecture.md)."""

    name: str
    unit: str
    default: float | None = None


class RelationRealization(Persisted):
    """How the data says a relation holds (docs/engineering/architecture.md),
    reviewed like a join: `distance_within`, a row of `domain_table` is in the relation
    with a row of `range_table` when the straight-line distance on the sphere between their
    coordinates (each table's TableKnowledge.geo) is within the value a use of the relation
    holds, in metres. One relation may be realized between several pairs of tables (근처:
    apartments to stations, apartments to stores); a use reads the pair of its own."""

    kind: Literal["distance_within"] = "distance_within"
    domain_table: str
    range_table: str


class RelationType(Persisted):
    """A kind of relation documents state between instances (담당한다, 출시했다), or one a
    concept's definition is made of (근처: within a distance of).

    Database relations follow from columns (ConceptRelation); these are the ones
    written in words, approved once and then recognized in every document.
    """

    name: str
    label: str
    description: str = ""
    # The concepts it relates; "" when any (a relation a definition named, its ends not
    # yet said).
    domain: str  # concept
    range: str  # concept
    source: str = ""
    # Its words in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}
    parameter: RelationParameter | None = Field(default=None, exclude_if=lambda v: v is None)
    # How the data realizes it, each a person reviewed (edit.RelationRealize). None: the
    # relation is words only, and a definition using it is not counted. Additive.
    realizations: list[RelationRealization] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )


class Individual(Persisted):
    """A named thing definitions speak of ("봄날카페", "강남역"): one item every definition
    naming it points to, with its own other words and languages, later bound to a value
    of the data. `kind_of`: the concept or defined concept it is one of (a brand), when
    said (docs/engineering/architecture.md)."""

    name: str
    description: str = ""
    kind_of: str | None = Field(default=None, exclude_if=lambda v: v is None)
    synonyms: list[str] = []
    i18n: dict[str, TextForm] = {}
    source: str = ""
    added_by: str = ""
    added_at: datetime | None = None


class MetricKnowledge(Persisted):
    id: str  # table.metric_name
    name: str
    label: str
    description: str = ""
    synonyms: list[str] = []
    table: str
    aggregation: Aggregation
    target_column: str | None
    filters: list[Filter] = []
    time_column: str | None
    # A ratio: this value over another metric of the same table (its id).
    divide_by: str | None = None
    # As a ratio's denominator, the rows its definition counts: every row, those whose
    # measured value is missing among them ("지연 값이 없어도 포함하는 전체 운행 건수"), as
    # the analysis read its definition (interpret.Metric.denominator_scope). None: its
    # definition does not say so; a share of compared measures divides by the rows holding
    # a value of them (resolve_fields._defined_rows, D32). Additive.
    denominator_scope: Literal["all_rows"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # What its number is in time, measured (knowledge/semantics.py): events in a period,
    # the state of each day, or a total to that day; unknown when it could not be told.
    # None: not measured (knowledge from before this was).
    time_semantics: Literal["event", "state", "cumulative", "unknown"] | None = None
    unknowns: list[str] = []
    status: Literal["valid", "invalid"] = "valid"
    problems: list[str] = []
    # Why its last check has no verdict: the engine turned its query away (athena
    # QueryFailed.transient). Its status is the previous version's for the same SQL, or
    # invalid when there is none (verify.carry_unverified); checked again at the next
    # analysis. Not a third status: a release that reads two reads this one.
    unverified: str | None = None
    # A later analysis defined this metric differently; published definitions change
    # only by approval, so the new one waits here.
    proposed: MetricKnowledge | None = None
    # The analysis run that proposed it, so a person can tell when and why it appeared.
    proposed_by: str | None = None
    # Definitions a person declined: no later analysis proposes them again.
    declined: list[MetricComputation] = []
    # Its words in the knowledge's other languages (TextForm), by language.
    i18n: dict[str, TextForm] = {}
    # And each of its unknowns', by that unknown's words, then language: a description
    # alone (forms.py, kind "unknown"), written for those words (its basis). Additive: a
    # release that does not know it keeps it.
    unknown_forms: dict[str, dict[str, TextForm]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    # The business meaning it is one of (Meaning, knowledge/meanings.py): a person linked
    # it, with evidence and scope. Additive: a release that does not know it keeps it.
    meaning_id: str | None = Field(default=None, exclude_if=lambda value: value is None)


class DefinitionDay(Persisted):
    """One measured day of a definition pair: each metric's value that day, in the pair's
    order (None: no value that day)."""

    day: str
    values: tuple[float | None, float | None]


class SummaryMatch(Persisted):
    """What was measured of a pre-aggregated table and the row table it summarizes
    (knowledge/definitions.summary_pairs): over the groups the join between them meets,
    how many hold, in `column` (the summary's "table.column" of a count per group), the
    number of the row table's rows of that group."""

    column: str
    groups: int
    matched: int


class DefinitionPair(Persisted):
    """Two valid metrics that count one entity on different tables, with no filter: two
    definitions of one figure, or one figure written twice. Found from the structure only
    (knowledge/definitions.py), measured per day over the newest days; which is the
    project's definition is a person's decision (definition.decide), never a rule.

    `agree`: equal on every measured day (None: not measured); `smaller`: the metric whose
    value is below the other's on some measured day and above it on none, if one is (a
    smaller count, not a subset: containment is not measured)."""

    metrics: tuple[str, str]
    days: list[DefinitionDay] = []
    agree: bool | None = None
    smaller: str | None = None
    decided: str | None = None
    # A rate on a table of counts per group and one on the rows it counts: the group
    # counts measured against the rows. None: not such a pair.
    summary: SummaryMatch | None = Field(default=None, exclude_if=lambda v: v is None)


class NameCollision(Persisted):
    """A word several valid metrics are named by (a label, its alias, or a synonym), of
    one subject but defined apart (other conditions, another aggregation): a question
    saying it is asked which one is meant, never answered from one picked silently
    (knowledge/name_collisions.py, query/metric_choice.py). Found at publish from the
    structure alone; a person's term for the word answers it."""

    word: str
    metrics: list[str]


class TermRef(Persisted):
    """What a term points at: a table, a column of it, and optionally some of its values."""

    table: str | None = Field(default=None, description="database.table")
    column: str | None = None
    values: list[str] = Field(default=[], description="이 컬럼의 값 중 이 용어가 뜻하는 것")


class DefinitionCondition(Persisted):
    """One condition of a concept's definition: a column of a table, an operator and the
    value as the catalog writes it (definition_structure.DefinedCondition, kept)."""

    table: str
    column: str
    op: str
    value: str | list[str]


# How many values each operator of a definition's condition takes (the query's FilterOp).
_ONE = frozenset({"=", "!=", ">", ">=", "<", "<=", "like", "not like"})
_SOME = frozenset({"in", "not in"})
_NONE = frozenset({"is null", "is not null"})
# The most days a definition's rows may be counted within (a hundred years).
MOST_DAYS = 36_500


def normalized(c: DefinitionCondition) -> DefinitionCondition:
    """A definition's condition as one reading of it: its operator as the query writes it
    ("IN" is "in"), "=" of several values "in" of them, "!=" of several "not in", one value
    of a list of one (review N05, N06: a reading of "= [R, PG]" is "R or PG")."""
    op = c.op.strip().lower()
    value = c.value
    if isinstance(value, list) and len(value) > 1 and op in ("=", "!="):
        op = "in" if op == "=" else "not in"
    elif isinstance(value, list) and len(value) == 1 and op in _ONE:
        value = value[0]
    if op == c.op and value == c.value:
        return c
    return c.model_copy(update={"op": op, "value": value})


def condition_problem(c: DefinitionCondition) -> str | None:
    """What makes a definition's condition (normalized) one the query cannot read, said in its
    words; None when it is one (review E06: an operator of no meaning, a bound of no value)."""
    c = normalized(c)
    values = c.value if isinstance(c.value, list) else ([c.value] if c.value != "" else [])
    op = c.op
    said = f"{c.column} {c.op}"
    if op in _ONE:
        return None if len(values) == 1 else f"{said}: 값 하나"
    if op in _SOME:
        return None if values else f"{said}: 값 하나 이상"
    if op == "between":
        return None if len(values) == 2 else f"{said}: 값 둘"
    if op in _NONE:
        return None if not values else f"{said}: 값 없음"
    return f"{said}: 모르는 비교"


def structure_problems(structure: DefinitionStructure) -> list[str]:
    """Every part of a definition the query cannot read (condition_problem; days of rows out of
    1..MOST_DAYS), in its words: refused when kept, said when one kept before is asked."""
    found = [p for c in structure.conditions if (p := condition_problem(c))]
    for related in structure.related_rows:
        found += [p for c in related.conditions if (p := condition_problem(c))]
        days = related.within_days
        if days is not None and not 1 <= days <= MOST_DAYS:
            found.append(f"{related.table} {days}일: 1~{MOST_DAYS}일")
    for relation in structure.relations:
        found += [p for c in relation.conditions if (p := condition_problem(c))]
    return found


class DefinitionRelated(Persisted):
    """A requirement that rows of another table exist for it ("주문이 있는 고객"): that
    table, its conditions, and the days they fall in, counted on its time column."""

    table: str
    conditions: list[DefinitionCondition] = []
    within_days: int | None = None
    time_column: str | None = None
    # No such rows may exist ("90일 동안 대여가 없는 고객").
    absent: bool = Field(default=False, exclude_if=lambda value: not value)


class DefinitionRelation(Persisted):
    """A relation a definition puts its things in, to a concept, a defined concept or an
    individual ("봄날카페 근처, 300m"): the relation type, what it relates to, and the
    value this use holds (in the relation's unit), kept with the use so a default changed
    later never changes what was defined."""

    relation: str
    target_kind: Literal["concept", "term", "individual"]
    target: str
    value: float | None = Field(default=None, exclude_if=lambda v: v is None)
    # How the value bounds the relation: at most it ("500m 이내", <=), at least it ("1km 이상",
    # >=), or exactly it (=). None: not said (the value alone).
    op: Literal["<=", ">=", "="] | None = Field(default=None, exclude_if=lambda v: v is None)
    # What it relates to, said as conditions on the rows of the target's table: a named thing
    # read as a concept with a condition ("별마트": 매장 of brand = 별마트), not an individual
    # of its own. Additive.
    conditions: list[DefinitionCondition] = Field(default_factory=list, exclude_if=lambda v: not v)


class DefinitionStructure(Persisted):
    """A concept's definition read onto the catalog (core.knowledge.concept_definitions):
    the rows of `table` it names, under its conditions and requirements; `unmapped`, the
    parts of its words no column says (kept as words, never guessed). Which of it a
    question applies today is concept_definitions.applied."""

    table: str | None = None
    conditions: list[DefinitionCondition] = []
    related_rows: list[DefinitionRelated] = []
    unmapped: list[str] = []
    # The other concepts people defined it is made of, by their words ("프리미엄 장편
    # 영화는 프리미엄 영화 중 장편 영화"): referred to, never copied, so a change of one
    # is a change of this. Additive.
    uses: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    # The relations it is defined by (to concepts, defined concepts, individuals). Additive.
    relations: list[DefinitionRelation] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    # The defined concepts a person confirmed it is a kind of (an inference taken:
    # concept_inference), kept apart from what it is made of (`uses`). Additive.
    broader: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class Assumption(Persisted):
    """A concrete proposal Knoria made in a question back (a number for each value of a
    column it offered as options, or one written in its question) and what the person did
    with it: `offered`, the options as they were offered (none when the question wrote
    it); `agreed`, the one they picked or said yes to in their own words, empty when they
    took none (left it to Knoria, or did not know). A reply that leaves the choice back is
    no agreement: nothing is applied from it."""

    offered: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    agreed: str = Field(default="", exclude_if=lambda v: not v)


class TermKnowledge(Persisted):
    """A word of this project's own ("하늘별", "주요 국가"), defined by its users.

    Analysis cannot know these; a question that meets one asks, and the answer is kept
    here, versioned like the rest of the knowledge.
    """

    term: str
    meaning: str
    refers: list[TermRef] = []
    synonyms: list[str] = []
    # A person's choice of a default: a question that names no table of the family its
    # refers fall in (tables alike in structure, one per game: labels.table_families)
    # is answered from the one it names, and says so. At most one per family (edit.py).
    default_scope: bool = False
    # A person's choice of the asker's own scope (a default filter): a question reading a
    # table one of its refers names, and naming no value of that column (no condition, no
    # term or value of it, no breakdown by it, not "all"), is counted with the column held
    # to its values, and says so (query/default_filter.py). Opt-in, never inferred; each
    # refer names a table, a column and values, at most one per column (edit.py). Unlike
    # default_scope it picks no table: it narrows the rows of the tables read. Additive:
    # a release that does not know it reads the term without it, as before.
    default_filter: bool = Field(default=False, exclude_if=lambda value: not value)
    # Where it came from: the conversation that asked, and who answered.
    source: str
    added_by: str
    added_at: datetime
    # The term, its meaning and synonyms in the knowledge's other languages (TextForm:
    # the label the term, the description its meaning), by language.
    i18n: dict[str, TextForm] = {}
    # The business meaning it is one of, by id (its `meaning` is text): Meaning,
    # knowledge/meanings.py; a person linked it, with evidence and scope. Additive: a
    # release that does not know it keeps it.
    meaning_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # Its meaning read onto the catalog when a person defined it in words (a concept
    # definition): what its refers are made from (concept_definitions.refers_of) and what
    # the screen draws. Additive: a release that does not know it keeps it.
    structure: DefinitionStructure | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # A source's definition of its own data (a collection named by its name, a field of
    # one), not a name grouping collections by their service or group: its refers are the
    # tables it is about, and it is no scope of them (concept_roles.scope_terms). Additive:
    # a release that does not know it reads the term as before.
    describes_tables: bool = Field(default=False, exclude_if=lambda value: not value)
    # The document's definition it was adopted from (core.knowledge.document_definitions.
    # DocumentDefinition, as stored: its structure, document and citations): what a question
    # reads its code labels and route rules from once it is no candidate, as it read them
    # before (document_definitions.adopted). Additive: a release that does not know it
    # reads the term by its meaning and refers.
    document_definition: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # A person's answer to a proposal of Knoria's (Assumption): a term of its conversation
    # only (source conversation:), never of the knowledge. Agreed, it is this analysis's
    # assumption, applied and said in every answer of the conversation that reads it
    # (told_parts.assumed); offered and not agreed, the proposal is not made again.
    assumption: SkipJsonSchema[Assumption | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # A conversation's definition of the word, minted once from the person's reply into a
    # structure the catalog binds (core.query.held.HeldDefinition, as stored): applied by
    # the code wherever the spec refers to it. A session term's only (a conversation's or
    # an evaluation's): a change set never carries it (edit.py). Additive.
    held: SkipJsonSchema[dict[str, Any] | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The documents (by id; an import of a collection as collection:<id>:<import>) whose words
    # its meaning is in or may be, where its source is a person's conversation: a definition a
    # question back offered from a document, picked and kept, or a sentence a model wrote that
    # had read them (document_definitions.written_with). It is shown to those who may read
    # every one of them (core.query.firewall.visible), as the document's own definition is.
    # Additive: a release that does not know it keeps it.
    documents: SkipJsonSchema[list[str]] = Field(default=[], exclude_if=lambda v: not v)


class MeaningDecision(Persisted):
    """Who linked items as one meaning, when, and on what evidence (a person's review;
    a model or a document only proposes, with its evidence)."""

    decided_by: str
    decided_at: datetime
    evidence: list[str] = Field(min_length=1)
    # person: decided in review; carried: an explicit approval the project already held.
    source: Literal["person", "carried"] = "person"
    # Each member's definition as it was decided on ("metric:<id>" -> its digest,
    # meanings.definition): a member whose definition changed since is no longer taken as
    # this meaning without a person's review (meanings.stale). Additive.
    definitions: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)


class Meaning(Persisted):
    """One business meaning several items name: 재방문율, Return Visit Rate and 청솔지표
    linked as one, each item keeping its own definition (an item names it by
    `meaning_id`). The id never changes with a label, translation or alias; a different
    computation (another period, denominator, exclusion) is another meaning or variant,
    never the same one (knowledge/meanings.py). Published as a skos:Concept."""

    id: str
    # skos:prefLabel, one per language; skos:altLabel, the aliases (in-house names) per language.
    labels: dict[Language, str] = {}
    alt_labels: dict[Language, list[str]] = {}
    definition: str = ""
    scope_note: str = ""
    # The services or families it applies in; none: everywhere in the project.
    services: list[str] = []
    # A broader meaning (skos:broader): never a computation or join dependency.
    broader: str | None = None
    decision: MeaningDecision


class KnowledgeSnapshot(Persisted):
    # Publication preparation may run before the final writer. Carry its exact
    # normalization archive to that writer without adding it to the stored snapshot.
    _reference_normalization: dict[str, Any] | None = PrivateAttr(default=None)

    # The schema of the release that wrote it (SNAPSHOT_SCHEMA); stored before it: 1.
    schema_version: int = 1
    identifier_format: IdentifierFormat = Field(
        default="legacy", exclude_if=lambda value: value == "legacy"
    )
    # Explicitly approved binding -> scope overrides; absent bindings stay independent.
    identity_scopes: dict[str, str] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    # Non-semantic receipts: links themselves remain in identity_scopes, which older
    # scoped readers understand. Unlinked receipts only acknowledge an ambiguity.
    reference_reviews: list[ReferenceReview] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    _reference_cases: list[ReferenceCase] = PrivateAttr(default_factory=list)
    identifier_manifest: str = Field(default="", exclude_if=lambda value: not value)
    # Exact historical ID -> internal ID mappings from the reviewed manifest.
    table_aliases: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    project_id: str
    # The language its labels, descriptions and synonyms are written in (LANGUAGES): the
    # project's first knowledge language when its analysis wrote them; stored before
    # it: Korean. The other languages are each item's forms (i18n).
    base_language: str = "ko"
    version: int
    created_at: datetime
    analysis_runs: list[str]
    tables: list[TableKnowledge]
    joins: list[JoinKnowledge]
    # Relationships between two tables found to reach one row from every row (SameRows).
    # Additive: a release that does not know it keeps it and asks which is meant, as before.
    same_rows: list[SameRows] = Field(default_factory=list, exclude_if=lambda value: not value)
    # The sources whose tables' relationships were all read for it, each by the way they were
    # read (knowledge/same_rows.VERSION): of one not here, that two are not in `same_rows` may
    # say only that they were never compared (same_rows.never_read). Additive.
    same_rows_read: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # The row rules of each table as worked out on the whole knowledge, kept on the
    # knowledge one person sees (firewall.visible): figures leave those rows out even
    # where the rule reads what the person may not see. Never stored or sent.
    _row_rules: dict[str, Any] | None = PrivateAttr(default=None)
    _data_availability: dict[str, dict[str, str]] = PrivateAttr(default_factory=dict)
    # The tables a question's prompt is sent in full (query/linking.Linked); None: all.
    _linked: Any = PrivateAttr(default=None)
    # The tables and columns of the whole knowledge a person's view leaves out (firewall.
    # visible), as the question runner read them: what a knowledge search refuses.
    _hidden: tuple[frozenset[str], frozenset[str]] | None = PrivateAttr(default=None)
    # The joins a question's applied default filter never meets (JoinKnowledge.
    # scope_coverage 0), set by the plan for that question: its paths avoid them where
    # another reaches, refused as the data's where none does
    # (query/plan/resolve_tables.join_path). Never stored or sent.
    _scope_orphans: frozenset[str] = PrivateAttr(default=frozenset())
    shared_axes: list[SharedAxis] = []
    # Identifier columns of two tables with no join between them that hold the same
    # values, measured (the link stage's shared domains): the same subject, named in both.
    shared_domains: list[SharedAxis] = []
    # Pairs of shared values not published: why each is not (UnconfirmedPair.reason).
    unconfirmed_pairs: list[UnconfirmedPair] = []
    # Families a person confirmed are disjoint parts of one population, each with the
    # measurement it was confirmed on (edit.FamilyPartitioned). Additive: a release that
    # does not know it keeps it as it was and asks which member was meant, as before; it
    # does not raise schema_version.
    partitioned_families: list[FamilyPartition] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    code_domains: list[CodeDomain]
    code_sets: list[CodeSet] = []
    concepts: list[Concept]
    concept_relations: list[ConceptRelation] = []
    relation_types: list[RelationType] = []
    # The named things definitions speak of (Individual). Additive.
    individuals: list[Individual] = Field(default_factory=list, exclude_if=lambda v: not v)
    metrics: list[MetricKnowledge]
    # Valid metrics counting one entity on two tables, measured per day (definitions.py).
    definition_pairs: list[DefinitionPair] = []
    # Words several metrics of one subject defined apart are named by (NameCollision).
    # Additive: a release that does not know it keeps it and answers as before.
    name_collisions: list[NameCollision] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    terms: list[TermKnowledge] = []
    # Business meanings items are linked into (Meaning). Additive: a release that does not
    # know them keeps them and answers as before.
    meanings: list[Meaning] = Field(default_factory=list, exclude_if=lambda value: not value)
    # Approved source-context revisions. Their runtime interpretation requires schema 2.
    # Empty knowledge retains schema 1 so an unused feature does not raise the rollback floor.
    source_context: dict[str, str] = {}
    _source_context: dict[str, Any] | None = PrivateAttr(default=None)
    # Documents' definitions of words the data defines otherwise, not yet decided
    # (knowledge/document_definitions.DocumentDefinition), as the question's person may
    # read them: asked back (query/definition_choice.py). Never stored or sent.
    _document_definitions: list[Any] = PrivateAttr(default_factory=list)
    # What the documents state about the question's tables, read off the graph before the
    # question is written (application.questions: graph rules): each {document, kind,
    # about, says}. Shown to the writer as `document_rules` (core.query.intent).
    _document_rules: list[dict[str, str]] = PrivateAttr(default_factory=list)
    # The columns whose value labels a document gave (with_document_labels): table.column
    # -> the document. Never stored or sent.
    _document_labels: dict[str, str] = PrivateAttr(default_factory=dict)
    # What the documents say of a column by its own name (knowledge/columns_told), of those
    # its reader may read: table.column -> each document's name and its words. Never stored
    # or sent.
    _document_columns: dict[str, list[dict[str, str]]] = PrivateAttr(default_factory=dict)
    # Of those, the columns whose catalog labels the document's are shown beside (in the
    # question's language, the catalog's in another). Never stored or sent.
    _labels_beside_catalog: frozenset[str] = PrivateAttr(default=frozenset())
    # A view one person's data scope narrowed (firewall.visible): what is measured on it is
    # theirs alone, never kept for another. Never stored or sent.
    _scoped: bool = PrivateAttr(default=False)
    # The rows of each table that person may read, as the whole knowledge holds their rules
    # (query/row_scope.RowView): what their view leaves out may be what a rule is of. Never
    # stored or sent.
    _row_view: Any = PrivateAttr(default=None)
    # The default filters that person may not read, as code alone holds their questions to them
    # (query/withheld_defaults.Withheld). In no prompt, note or answer. Never stored or sent.
    _withheld_defaults: tuple[Any, ...] = PrivateAttr(default=())
    # What the columns kept from that person are called, and which of them tell rows apart
    # (knowledge/document_definitions.ColumnsKept): a document's words may name one. Never
    # stored or sent.
    _columns_kept: Any = PrivateAttr(default=None)
    # The metrics people made, changed or decided on (knowledge/metric_names.metrics_decided):
    # that person's view has no record of the edits that say so. None: it was not told. Never
    # stored or sent.
    _metrics_decided: frozenset[str] | None = PrivateAttr(default=None)
    # Changes people applied (knowledge/edit.py), in order. Each analysis replays them
    # over what it found, so a person's correction outlives the next re-analysis.
    edits: list[dict[str, Any]] = []

    @model_validator(mode="after")
    def _distinct_joins(self) -> KnowledgeSnapshot:
        # A reference found twice, or two joins under one id, read as one id per join
        # (knowledge/twin_joins.py): knowledge stored before is read the same way.
        from core.knowledge.twin_joins import distinct_joins

        joins = distinct_joins(self.joins, self.tables)
        if len(joins) != len(self.joins) or any(
            a.id != b.id for a, b in zip(joins, self.joins, strict=True)
        ):
            self.joins = joins
        return self

    @model_validator(mode="after")
    def _join_contract_schema(self) -> KnowledgeSnapshot:
        if any(join.verification is not None for join in self.joins) or any(
            table.proposed_row_identities or any(column.value_decisions for column in table.columns)
            for table in self.tables
        ):
            self.schema_version = max(4, self.schema_version)
        return self

    def table(self, table_id: str) -> TableKnowledge:
        table_id = self.table_aliases.get(table_id, table_id)
        return next(t for t in self.tables if t.id == table_id)
