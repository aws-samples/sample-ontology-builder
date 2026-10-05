"""A Parquet footer read for its columns' compressed bytes (analysis/footer.py): checked
against what DuckDB, which wrote the file, says of the same file's column chunks."""

import struct
from pathlib import Path

import duckdb
import pytest

from knoria_core.analysis.footer import TAIL, NotParquet, column_bytes, footer_length


def _written(tmp_path: Path, row_groups: int) -> Path:
    path = tmp_path / "t.parquet"
    db = duckdb.connect()
    db.execute(
        f"COPY (SELECT i AS ref, 'v' || (i % 7) AS label, i * 1.5 AS amount, i % 2 = 0 AS flag "
        f"FROM range(5000) t(i)) TO '{path}' (FORMAT PARQUET, ROW_GROUP_SIZE {5000 // row_groups})"
    )
    return path


@pytest.mark.parametrize("row_groups", [1, 5])
def test_each_column_s_compressed_bytes_are_duckdb_s_over_every_row_group(tmp_path, row_groups):
    path = _written(tmp_path, row_groups)
    data = path.read_bytes()
    length = footer_length(data[-TAIL:])
    found = column_bytes(data[-TAIL - length : -TAIL])
    db = duckdb.connect()
    said = dict(
        db.execute(
            "SELECT path_in_schema, sum(total_compressed_size) FROM parquet_metadata(?) GROUP BY 1",
            [str(path)],
        ).fetchall()
    )
    assert found == {str(k): int(v) for k, v in said.items()}
    assert set(found) == {"ref", "label", "amount", "flag"}


def test_a_tail_that_is_no_parquet_file_s_is_said():
    with pytest.raises(NotParquet):
        footer_length(b"\x00" * 8)
    with pytest.raises(NotParquet):
        column_bytes(b"\x19\x0c")  # a list header, then the footer ends
    assert footer_length(struct.pack("<I", 42) + b"PAR1") == 42
