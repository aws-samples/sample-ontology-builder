"""What a Parquet file holds per column, from its footer alone: the compressed bytes of each
top-level column's chunks (FileMetaData.row_groups[].columns[].meta_data
.total_compressed_size, by path_in_schema[0]).

The footer is Thrift's compact protocol. Only the fields read here are decoded; every other
field is skipped by its type, so a writer's extra fields (statistics, indexes, encryption
metadata) are passed over unread: no value of the data is taken from it.
"""

import struct

MAGIC = b"PAR1"
# The file's last 8 bytes: the footer's length (4, little-endian) and the magic.
TAIL = 8

# Compact protocol types.
_STOP, _TRUE, _FALSE, _BYTE, _I16, _I32, _I64, _DOUBLE, _BINARY, _LIST, _SET, _MAP, _STRUCT = (
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
)  # fmt: skip


class NotParquet(ValueError):
    """The bytes are not a Parquet file's tail or footer."""


def footer_length(tail: bytes) -> int:
    """The footer's length, from the file's last TAIL bytes."""
    if len(tail) != TAIL or tail[4:] != MAGIC:
        raise NotParquet("no Parquet magic")
    (length,) = struct.unpack("<I", tail[:4])
    return length


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def byte(self) -> int:
        if self.at >= len(self.data):
            raise NotParquet("footer ends early")
        value = self.data[self.at]
        self.at += 1
        return value

    def varint(self) -> int:
        shift = value = 0
        while True:
            b = self.byte()
            value |= (b & 0x7F) << shift
            if not b & 0x80:
                return value
            shift += 7
            if shift > 70:
                raise NotParquet("varint too long")

    def zigzag(self) -> int:
        n = self.varint()
        return (n >> 1) ^ -(n & 1)

    def binary(self) -> bytes:
        n = self.varint()
        if self.at + n > len(self.data):
            raise NotParquet("binary past the footer")
        value = self.data[self.at : self.at + n]
        self.at += n
        return value

    def fields(self):
        """Each field header of the struct here: (id, type), until its stop."""
        last = 0
        while True:
            head = self.byte()
            kind = head & 0x0F
            if kind == _STOP:
                return
            delta = head >> 4
            field = last + delta if delta else self.zigzag()
            last = field
            yield field, kind

    def list_header(self) -> tuple[int, int]:
        head = self.byte()
        size, kind = head >> 4, head & 0x0F
        if size == 15:
            size = self.varint()
        return size, kind

    def skip(self, kind: int) -> None:
        if kind in (_TRUE, _FALSE):
            return
        if kind == _BYTE:
            self.byte()
        elif kind in (_I16, _I32, _I64):
            self.varint()
        elif kind == _DOUBLE:
            self.at += 8
        elif kind == _BINARY:
            self.binary()
        elif kind in (_LIST, _SET):
            size, inner = self.list_header()
            for _ in range(size):
                self.skip_element(inner)
        elif kind == _MAP:
            size = self.varint()
            if size:
                kinds = self.byte()
                for _ in range(size):
                    self.skip_element(kinds >> 4)
                    self.skip_element(kinds & 0x0F)
        elif kind == _STRUCT:
            for _, inner in self.fields():
                self.skip(inner)
        else:
            raise NotParquet(f"unknown type {kind}")

    def skip_element(self, kind: int) -> None:
        # In a list, a bool is a whole byte.
        if kind in (_TRUE, _FALSE):
            self.byte()
        else:
            self.skip(kind)


def column_bytes(footer: bytes, groups: list[int] | None = None) -> dict[str, int]:
    """Each top-level column's compressed bytes over the file's row groups; each row
    group's compressed bytes (its chunks') appended to `groups`, the file's layout."""
    r = _Reader(footer)
    found: dict[str, int] = {}
    for field, kind in r.fields():
        if field == 4 and kind == _LIST:  # row_groups
            size, inner = r.list_header()
            for _ in range(size):
                if inner != _STRUCT:
                    raise NotParquet("row group is no struct")
                before = sum(found.values())
                _row_group(r, found)
                if groups is not None:
                    groups.append(sum(found.values()) - before)
        else:
            r.skip(kind)
    return found


def _row_group(r: _Reader, found: dict[str, int]) -> None:
    for field, kind in r.fields():
        if field == 1 and kind == _LIST:  # columns
            size, inner = r.list_header()
            for _ in range(size):
                if inner != _STRUCT:
                    raise NotParquet("column chunk is no struct")
                _chunk(r, found)
        else:
            r.skip(kind)


def _chunk(r: _Reader, found: dict[str, int]) -> None:
    for field, kind in r.fields():
        if field == 3 and kind == _STRUCT:  # meta_data
            path, size = _meta(r)
            if path:
                found[path] = found.get(path, 0) + size
        else:
            r.skip(kind)


def _meta(r: _Reader) -> tuple[str, int]:
    path, size = "", 0
    for field, kind in r.fields():
        if field == 3 and kind == _LIST:  # path_in_schema
            n, inner = r.list_header()
            parts = (
                [r.binary().decode("utf-8", "replace") for _ in range(n)]
                if inner == _BINARY
                else []
            )
            if not parts:
                for _ in range(n):
                    r.skip_element(inner)
            path = parts[0] if parts else ""
        elif field == 7 and kind == _I64:  # total_compressed_size (6: uncompressed)
            size = r.zigzag()
        else:
            r.skip(kind)
    return path, size
