import pytest
import sqlglot
from pydantic import ValidationError

from core.sources.csv_files import (
    CsvColumn,
    CsvFormatError,
    CsvTableSpec,
    HeaderChanged,
    as_text,
    ctas_sql,
    held_type,
    infer_type,
    leading_zero_rows_sql,
    lossy_rows_sql,
    preview,
    raw_table_ddl,
    reimported_spec,
    retyped,
    safe_identifier,
)


def test_utf8_comma_file_with_english_headers():
    data = b"guid,payment_amount,base_dt,is_vip\nu1,100.5,2026-09-01,true\nu2,7,2026-09-02,false\n"

    result = preview(data, "uploads/Sales Txn.csv")

    assert (result.encoding, result.delimiter) == ("utf-8-sig", ",")
    assert result.spec.table_name == "sales_txn"
    assert [(c.name, c.type) for c in result.spec.columns] == [
        ("guid", "string"),
        ("payment_amount", "decimal"),
        ("base_dt", "date"),
        ("is_vip", "boolean"),
    ]
    assert result.rows[0] == ["u1", "100.5", "2026-09-01", "true"]


def test_cp949_tab_file_with_korean_headers_keeps_them_as_descriptions():
    data = "국가코드\t국가명\t인구\nKR\t대한민국\t51000000\nJP\t일본\t125000000\n".encode("cp949")

    result = preview(data, "국가.tsv")

    assert (result.encoding, result.delimiter) == ("cp949", "\t")
    assert result.spec.table_name == "table"  # no ASCII in the file name
    assert [(c.name, c.source_name, c.type) for c in result.spec.columns] == [
        ("col_1", "국가코드", "string"),
        ("col_2", "국가명", "string"),
        ("col_3", "인구", "bigint"),
    ]


def test_a_multibyte_character_cut_at_the_sample_end_is_not_a_wrong_encoding():
    full = "name,city\nkim,서울\nlee,부산\n".encode()
    result = preview(full[:-2], "people.csv")  # cuts the last character in half

    assert result.encoding == "utf-8-sig"
    assert result.rows == [["kim", "서울"]]  # the cut-off last line is dropped


def test_duplicate_and_numeric_headers_get_distinct_names():
    result = preview(b"2024,2024,Amount (KRW)\n1,2,3\n", "x.csv")

    assert [c.name for c in result.spec.columns] == ["_2024", "_2024_2", "amount_krw"]


@pytest.mark.parametrize(
    "values, expected",
    [
        (["1", "-2", ""], "bigint"),
        # Written with decimals: held as written, a decimal; an exponent makes a double.
        (["1", "2.5"], "decimal"),
        (["1.5e3", "2.5"], "double"),
        (["2026-01-01", "2026-12-31"], "date"),
        (["2026-01-01 10:00:00", "2026-01-01T11:30"], "timestamp"),
        (["TRUE", "false"], "boolean"),
        (["1", "abc"], "string"),
        # Thousands grouped by commas, exactly, are the number (spreadsheets' amounts);
        # a comma anywhere else is no such number.
        (["100", "1,100"], "bigint"),
        (["1,100", "2,000", "-1,234,567"], "bigint"),
        (["168,000.5", "2.25"], "decimal"),
        (["1,23", "4,56"], "string"),
        (["1,100", "12,34"], "string"),
        (["012,345", "1,000"], "string"),
        (["1,0000"], "string"),
        # Grouped or not, 19 digits are more than bigint holds: kept as written.
        (["1,234,567,890,123,456,789"], "string"),
        (["", " "], "string"),
        # Beyond bigint: an id of 19 digits and more is kept as written, not rounded.
        (["12345678901234567890"], "string"),
        (["1234567890123456789", "1234567890123456790"], "string"),
        # A leading zero is part of a code (a zip, a phone number, a store code).
        (["04524", "13494"], "string"),
        (["000123", "120001"], "string"),
        (["0", "10", "-3"], "bigint"),
        (["0.5", "12.25"], "decimal"),
        # More digits than a double holds, a decimal holds them; more than it holds
        # are kept as written.
        (["1234567890.1234567"], "decimal"),
        (["1" + "0" * 30 + ".12345678"], "string"),
    ],
)
def test_type_inference(values, expected):
    assert infer_type(values) == expected


def test_a_semicolon_files_comma_is_not_read_as_thousands():
    """Where ; parts the fields a comma is the decimal one: 1,234 may be one and a
    fraction, and is not read as a thousand."""
    assert infer_type(["1,234", "5,678"], grouped=False) == "string"
    data = b"a;b\n1,234;x\n5,678;y\n"
    assert preview(data, "eu.csv").spec.columns[0].type == "string"


def test_a_comma_amount_after_the_inference_sample_is_checked_by_import():
    data = ("amount\n" + "100\n" * 200 + '"1,100"\n' + "200\n").encode()
    result = preview(data, "amount.csv")
    assert result.spec.columns[0].type == "bigint"
    # Preview cannot prove later rows safe. Import's existing check must keep detecting
    # a nonempty string that TRY_CAST cannot read, rather than silently dropping it.
    check = lossy_rows_sql("db", "raw", result.spec)
    assert check is not None and "TRY_CAST(NULLIF(trim(\"amount\"), '') AS bigint)" in check
    assert "IS NULL" in check


def test_grouped_thousands_import_as_numbers_and_a_stray_comma_still_stops_it():
    """Beyond the sample too: 1,100 and -1,234,567.5 convert (not lost, cast as numbers);
    1,2 and 012,345 do not, and are counted lost as before, so the import stops rather
    than read them as 12 or 12345."""
    import duckdb

    spec = CsvTableSpec(
        table_name="t",
        columns=[CsvColumn(name="n", type="bigint"), CsvColumn(name="x", type="double")],
    )
    db = duckdb.connect()
    db.execute("CREATE SCHEMA db")
    db.execute("CREATE TABLE db.raw (n VARCHAR, x VARCHAR)")
    db.execute(
        "INSERT INTO db.raw VALUES ('1,100', '-1,234,567.5'), ('+2,000', '1,000'), ('7', '2.5')"
    )
    assert db.execute(lossy_rows_sql("db", "raw", spec, grouped=True)).fetchone() == (0, 0)
    select = ctas_sql("db", "raw", "t", spec, "s3://x/", grouped=True).split(" AS SELECT ", 1)[1]
    rows = db.execute(f"SELECT {select}").fetchall()
    assert rows == [(1100, -1234567.5), (2000, 1000.0), (7, 2.5)]
    db.execute("INSERT INTO db.raw VALUES ('1,2', '012,345')")
    assert db.execute(lossy_rows_sql("db", "raw", spec, grouped=True)).fetchone() == (1, 1)
    # Without grouping (a ; file), a grouped value is lost as before.
    assert db.execute(lossy_rows_sql("db", "raw", spec)).fetchone() == (3, 3)


def test_unreadable_and_empty_files_are_rejected():
    with pytest.raises(CsvFormatError):
        preview(b"", "empty.csv")
    with pytest.raises(CsvFormatError):
        preview(bytes([0xFF, 0xFE, 0x00, 0x81, 0x81, 0x81]) * 10, "binary.csv")


def test_spec_rejects_unsafe_or_duplicate_names():
    with pytest.raises(ValidationError):
        CsvTableSpec(table_name="Sales-Txn", columns=[CsvColumn(name="a", type="string")])
    with pytest.raises(ValidationError):
        CsvTableSpec(
            table_name="t",
            columns=[CsvColumn(name="a", type="string"), CsvColumn(name="a", type="bigint")],
        )


SPEC = CsvTableSpec(
    table_name="sales",
    columns=[
        CsvColumn(name="guid", type="string"),
        CsvColumn(name="amt", type="double"),
        CsvColumn(name="at", type="timestamp"),
    ],
)


def test_generated_sql_is_valid():
    ddl = raw_table_ddl("knoria_s1", "sales__raw", SPEC, "s3://lake/raw/sales/", "\t")
    sqlglot.parse_one(ddl, dialect="hive")
    assert "'separatorChar' = '\\t'" in ddl
    assert "skip.header.line.count" in ddl

    ctas = ctas_sql("knoria_s1", "sales__raw", "sales", SPEC, "s3://lake/tables/sales/")
    sqlglot.parse_one(ctas, dialect="trino")
    assert "TRY_CAST(NULLIF(trim(\"amt\"), '') AS double)" in ctas
    assert "format = 'PARQUET'" in ctas

    lossy = lossy_rows_sql("knoria_s1", "sales__raw", SPEC)
    sqlglot.parse_one(lossy, dialect="trino")
    assert '"guid"' not in lossy  # text columns cannot lose values
    # Thousands' commas read: still Athena's SQL.
    for grouped in (
        ctas_sql("knoria_s1", "sales__raw", "sales", SPEC, "s3://l/", grouped=True),
        lossy_rows_sql("knoria_s1", "sales__raw", SPEC, grouped=True),
    ):
        assert grouped is not None and "replace(" in grouped
        sqlglot.parse_one(grouped, dialect="trino")


def test_all_text_table_needs_no_loss_check():
    spec = CsvTableSpec(table_name="t", columns=[CsvColumn(name="a", type="string")])
    assert lossy_rows_sql("db", "raw", spec) is None


def test_safe_identifier():
    assert safe_identifier("  Payment Amount (KRW) ", "c") == "payment_amount_krw"
    assert safe_identifier("금액", "col_3") == "col_3"
    assert safe_identifier("9lives", "c") == "_9lives"


def test_codes_with_leading_zeros_and_long_ids_keep_their_text():
    sample = (
        b"zip,phone,store_code,amount\n"
        b"04524,01012345678,000123,1000\n"
        b"06236,01098765432,004511,2000\n"
        b"13494,01055550000,120001,1500\n"
    )
    found = {c.name: c.type for c in preview(sample, "stores.csv").spec.columns}
    assert found == {"zip": "string", "phone": "string", "store_code": "string", "amount": "bigint"}


def test_a_value_its_type_would_change_is_counted_as_lost_beyond_the_sample():
    import duckdb

    spec = CsvTableSpec(
        table_name="t",
        columns=[CsvColumn(name="n", type="bigint"), CsvColumn(name="x", type="double")],
    )
    db = duckdb.connect()
    db.execute("CREATE SCHEMA db")
    db.execute("CREATE TABLE db.raw (n VARCHAR, x VARCHAR)")
    # Past the rows a schema was proposed from: a leading zero, a sign, a word.
    db.execute(
        "INSERT INTO db.raw VALUES ('7', '1.5'), ('007', '01.5'), ('+8', '2'), ('abc', 'x'),"
        " ('', '')"
    )
    lost = db.execute(lossy_rows_sql("db", "raw", spec)).fetchone()
    assert lost == (2, 2)  # 007 and abc; 01.5 and x


def test_codes_with_a_leading_zero_beyond_the_sample_are_counted_apart():
    import duckdb

    spec = CsvTableSpec(
        table_name="t",
        columns=[
            CsvColumn(name="n", type="bigint"),
            CsvColumn(name="x", type="double"),
            CsvColumn(name="s", type="string"),
        ],
    )
    db = duckdb.connect()
    db.execute("CREATE SCHEMA db")
    db.execute("CREATE TABLE db.raw (n VARCHAR, x VARCHAR, s VARCHAR)")
    db.execute(
        "INSERT INTO db.raw VALUES ('7', '0.5', '01'), ('007', '01.5', 'a'), ('0', '-02', ''),"
        " ('abc', 'x', ''), ('', '', '')"
    )
    sql = leading_zero_rows_sql("db", "raw", spec)
    assert sql is not None
    assert '"s"' not in sql
    assert db.execute(sql).fetchone() == (1, 2)  # 007; 01.5 and -02 (0 and 0.5 are numbers)
    assert leading_zero_rows_sql("db", "raw", as_text(spec, ["n", "x"])) is None


def test_a_decimal_column_is_held_with_the_digits_its_whole_file_writes():
    """The first rows propose decimal; the file's every value sets its digits, so none is
    rounded on the way in (a value further down with more decimals than the sample's), an
    exponent further down makes it a double, and a number past DECIMAL's 38 digits text."""
    import duckdb

    from core.sources.csv_files import decimal_shape_sql, decimal_types

    spec = CsvTableSpec(
        table_name="t",
        columns=[
            CsvColumn(name="k", type="string"),
            CsvColumn(name="x", type="decimal"),
            CsvColumn(name="y", type="decimal"),
            CsvColumn(name="z", type="decimal"),
        ],
    )
    db = duckdb.connect()
    db.execute("CREATE SCHEMA db")
    db.execute("CREATE TABLE db.raw (k VARCHAR, x VARCHAR, y VARCHAR, z VARCHAR)")
    huge = "1" + "0" * 36 + ".25"
    db.execute(
        "INSERT INTO db.raw VALUES ('a', '17.475', '1.5', '2.5'), ('b', '-1,234.5', '2e3', ''),"
        f" ('c', '0.0005', '', '{huge}'), ('d', '', '3', '7')"
    )
    shape_sql = decimal_shape_sql("db", "raw", spec, grouped=True)
    assert shape_sql is not None
    cursor = db.execute(shape_sql)
    names = [d[0] for d in cursor.description]
    typed, decimals = decimal_types(spec, dict(zip(names, cursor.fetchone(), strict=True)))
    assert {c.name: c.type for c in typed.columns} == {
        "k": "string",
        "x": "decimal",
        "y": "double",
        "z": "string",
    }
    assert decimals == {"x": (8, 4)}  # 1234 before the point, 0005 after it
    assert db.execute(
        lossy_rows_sql("db", "raw", typed, grouped=True, decimals=decimals)
    ).fetchone() == (0, 0)
    select = ctas_sql("db", "raw", "t", typed, "s3://x/", grouped=True, decimals=decimals)
    rows = db.execute(f"SELECT x FROM (SELECT {select.split(' AS SELECT ', 1)[1]})").fetchall()
    assert [None if v is None else str(v) for (v,) in rows] == [
        "17.4750",
        "-1234.5000",
        "0.0005",
        None,
    ]


def test_a_decimal_column_is_not_cast_before_its_digits_are_measured():
    spec = CsvTableSpec(table_name="t", columns=[CsvColumn(name="x", type="decimal")])
    with pytest.raises(ValueError):
        ctas_sql("db", "raw", "t", spec, "s3://x/")


ROW = b"id,price,rate,code,day\n1,12.50,1e-3,0042,2026-01-01\n2,3.5,2e-3,0043,2026-01-02\n"


def test_a_file_read_again_turns_only_its_doubles_into_the_decimals_it_writes():
    fresh = preview(ROW, "t.csv").spec
    assert [c.type for c in fresh.columns] == ["bigint", "decimal", "double", "string", "date"]
    # As an import before exact numbers kept it, a person's choices in it: the price a
    # double, the code a number, the day text.
    kept = retyped(
        fresh.model_copy(update={"table_name": "prices"}),
        {"price": "double", "code": "bigint", "day": "string"},
    )

    again = reimported_spec(kept, fresh)

    assert again.table_name == "prices"
    assert [(c.name, c.type) for c in again.columns] == [
        ("id", "bigint"),
        ("price", "decimal"),
        ("rate", "double"),
        ("code", "bigint"),
        ("day", "string"),
    ]


@pytest.mark.parametrize(
    "header", [b"id,cost,rate,code,day", b"id,rate,price,code,day", b"id,price,rate,code"]
)
def test_a_file_read_again_whose_columns_changed_is_refused(header):
    kept = preview(ROW, "t.csv").spec
    fresh = preview(header + b"\n1,2.5,3.5,4,5\n", "t.csv").spec

    with pytest.raises(HeaderChanged, match="컬럼이 처음 가져온 때와 다릅니다"):
        reimported_spec(kept, fresh)


def test_a_catalog_type_is_read_as_the_column_type_it_holds():
    assert held_type("decimal(12,2)") == "decimal"
    assert held_type("DOUBLE") == "double"
    assert held_type("varchar(20)") == "string"
    assert held_type("array<string>") is None
