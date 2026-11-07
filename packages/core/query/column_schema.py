"""Output roles carried with an answer, not inferred from its values or labels."""

from collections.abc import Sequence
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

Role = Literal["dimension", "dimension_label", "dimension_kind", "measure", "unknown"]
_COMPANIONS = frozenset({"dimension_label", "dimension_kind"})


class ColumnRole(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", revalidate_instances="always")

    role: Role
    of: StrictInt | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _reference_shape(self) -> Self:
        if self.role in _COMPANIONS:
            if self.of is None or self.of < 0:
                raise ValueError("A companion column needs a nonnegative dimension index")
        elif self.of is not None:
            raise ValueError("Only a companion column can reference a dimension")
        return self


class ColumnSchema(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        revalidate_instances="always",
        json_schema_serialization_defaults_required=True,
    )

    version: Literal[1] = 1
    columns: tuple[ColumnRole, ...]

    @model_validator(mode="before")
    @classmethod
    def _strict_version(cls, value: object) -> object:
        if (
            isinstance(value, dict)
            and "version" in value
            and (type(value["version"]) is not int or value["version"] != 1)
        ):
            raise ValueError("Unsupported column schema version")
        return value

    @model_validator(mode="after")
    def _references(self) -> Self:
        for column in self.columns:
            if column.of is not None:
                if column.of >= len(self.columns):
                    raise ValueError("A companion dimension index is outside the output")
                if self.columns[column.of].role != "dimension":
                    raise ValueError("A companion must reference a dimension")
        return self


def read_schema(columns: Sequence[object], value: object) -> ColumnSchema | None:
    """Isolate unknown or malformed metadata without rejecting a legacy answer.

    Revalidate even model instances: model_copy/model_construct can bypass Pydantic
    validation. Absence never creates metadata from an old answer's other fields.
    """
    if value is None:
        return None
    try:
        if isinstance(value, ColumnSchema):
            value = value.model_dump(mode="python")
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            return None
        schema = ColumnSchema.model_validate(value)
        return schema if len(schema.columns) == len(columns) else None
    except ValidationError, TypeError, ValueError, AttributeError:
        return None


def unknown_schema(width: int) -> ColumnSchema:
    if type(width) is not int or width < 0:
        raise ValueError("The output width must be a nonnegative integer")
    return ColumnSchema(columns=tuple(ColumnRole(role="unknown") for _ in range(width)))


def project_schema(schema: ColumnSchema | None, indices: Sequence[int]) -> ColumnSchema | None:
    """Apply the same ordered, nonduplicating projection as the output columns."""
    if not isinstance(schema, ColumnSchema):
        return None
    checked = read_schema(schema.columns, schema)
    if checked is None:
        return None
    if any(
        type(index) is not int or index < 0 or index >= len(checked.columns) for index in indices
    ) or len(set(indices)) != len(indices):
        return None
    positions = {old: new for new, old in enumerate(indices)}
    result = []
    for index in indices:
        column = checked.columns[index]
        if column.of is None:
            result.append(ColumnRole(role=column.role))
        elif column.of in positions:
            result.append(ColumnRole(role=column.role, of=positions[column.of]))
        else:
            result.append(ColumnRole(role="unknown"))
    return ColumnSchema(columns=tuple(result))
