"""Load staged JSON text fields with Hive's JSON SerDe, then create typed Parquet."""

from core.analysis.profile import ident, literal
from core.sources.csv_files import CsvTableSpec, _typed
from core.sources.json_files import SYSTEM, JsonTable


def validate_spec(prepared: JsonTable, spec: CsvTableSpec) -> None:
    if [c.name for c in spec.columns] != [c.name for c in prepared.spec.columns]:
        raise ValueError("JSON 컬럼 이름과 순서가 미리보기와 다릅니다.")
    for original, chosen in zip(prepared.spec.columns, spec.columns, strict=True):
        if original.name in SYSTEM and chosen.type != original.type:
            raise ValueError("JSON 구조 키의 타입은 변경할 수 없습니다.")
        if chosen.type == "decimal":
            # A CSV's decimals are measured on its text (csv_files.decimal_shape_sql); a JSON
            # number is read as the number it is.
            raise ValueError("JSON 숫자는 decimal로 바꿀 수 없습니다. double을 쓰세요.")
        if chosen.type == "timestamp" and original.type != "timestamp":
            raise ValueError("시간대나 시간 정밀도를 잃지 않도록 이 컬럼은 문자열로 유지하세요.")


def raw_ddl(database: str, table: str, prepared: JsonTable, location: str) -> str:
    columns = ", ".join(f"`{name}` string" for name in prepared.raw_columns)
    return (
        f"CREATE EXTERNAL TABLE `{database}`.`{table}` ({columns}) "
        "ROW FORMAT SERDE 'org.apache.hive.hcatalog.data.JsonSerDe' "
        f"STORED AS TEXTFILE LOCATION {literal(location)}"
    )


def _projection(prepared: JsonTable, spec: CsvTableSpec) -> list[tuple[str, str, str]]:
    validate_spec(prepared, spec)
    result = []
    for raw, column in zip(prepared.raw_columns, spec.columns, strict=True):
        cast = _typed(column.model_copy(update={"name": raw})).rsplit(" AS ", 1)[0]
        result.append((raw, column.name, cast))
    return result


def ctas(database: str, raw: str, prepared: JsonTable, spec: CsvTableSpec, location: str) -> str:
    select = ", ".join(f"{cast} AS {ident(name)}" for _, name, cast in _projection(prepared, spec))
    return (
        f"CREATE TABLE {ident(database)}.{ident(spec.table_name)} "
        f"WITH (format = 'PARQUET', write_compression = 'SNAPPY', "
        f"external_location = {literal(location)}) "
        f"AS SELECT {select} FROM {ident(database)}.{ident(raw)}"
    )


def lossy_sql(database: str, raw: str, prepared: JsonTable, spec: CsvTableSpec) -> str | None:
    checks = []
    for original, column, (physical, name, cast) in zip(
        prepared.spec.columns, spec.columns, _projection(prepared, spec), strict=True
    ):
        if column.type == "string":
            continue
        # A JSON empty string is not JSON null. Numeric IDs must not change spelling.
        changed = "false"
        if column.type == "bigint":
            changed = f"CAST({cast} AS VARCHAR) <> trim({ident(physical)})"
        if column.type == "double":
            # Reject any decimal representation whose conversion changes its value.
            changed = f"NOT is_finite({cast})"
            if original.type != "double":
                changed += (
                    f" OR length(regexp_replace({ident(physical)}, '[^0-9]', '')) > 15"
                    f" OR regexp_like({ident(physical)}, '^[+-]?0[0-9]')"
                )
        checks.append(
            f"count_if({ident(physical)} IS NOT NULL AND "
            f"({cast} IS NULL OR {changed})) AS {ident(name)}"
        )
    return f"SELECT {', '.join(checks)} FROM {ident(database)}.{ident(raw)}" if checks else None
