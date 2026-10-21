"""The physical catalog of a source: what capture produces and analysis consumes."""

from datetime import datetime

from pydantic import BaseModel, Field


class SourceValueLabel(BaseModel):
    """What one value of a column means, as a source's code table says it
    (source_context.code_table): its meaning, the label a screen shows for it, and the
    category the table puts it in."""

    meaning: str = ""
    display: str = ""
    category: str = ""


# Labels a prompt carries per column; a longer list is cut (labels_shown).
SHOWN_LABELS = 60


def label_text(label: object) -> str:
    """A value's label as a prompt reads it: its meaning, its screen label, its category
    (any object with those three, a catalog's or a knowledge's ValueLabel)."""
    meaning, display, category = (
        str(getattr(label, name, "") or "") for name in ("meaning", "display", "category")
    )
    text = meaning or display
    if display and display != meaning:
        text += f" (화면 표시: {display})"
    if category:
        text += f" [{category}]"
    return text


def labels_shown(labels: dict[str, object], limit: int = SHOWN_LABELS) -> dict[str, str]:
    return {code: label_text(label) for code, label in list(labels.items())[:limit]}


class Column(BaseModel):
    name: str
    type: str
    description: str = ""
    # Each value's label, by value: only on the copy an analysis interprets (its comment's
    # code list, a context's code table over it: source_context.project.interpreted_catalog),
    # never on a captured catalog.
    value_labels: dict[str, SourceValueLabel] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )


class Table(BaseModel):
    database: str
    name: str
    description: str = ""
    table_type: str = ""
    location: str = ""
    # How its files are written, from the storage descriptor ("parquet", "orc", "text",
    # "json", ...; "" when the catalog does not say).
    storage_format: str = ""
    columns: list[Column]
    partition_keys: list[Column] = []

    @property
    def qualified_name(self) -> str:
        return f"{self.database}.{self.name}"


class Catalog(BaseModel):
    captured_at: datetime
    databases: list[str]
    tables: list[Table]
