"""What an ORC file holds per column, from its tail and its stripes' footers alone: the bytes
of each top-level column's streams (StripeFooter.streams[].length, by Stream.column), over
the stripes read.

The PostScript (the file's last bytes, never compressed) says how long the file's footer is
and how it is compressed. The footer gives the stripes (where each one's footer is) and the
types (which column ids each top-level field spans: a nested field's ids follow its own, in
preorder). Each stripe's footer lists its streams: a column's data, lengths, dictionary,
presence and row index, each with its length on disk. Every stream of a field counts, its
index too: what a query reading the field may read.

Protocol Buffers' wire format: only the fields read here are decoded; every other field is
skipped by its wire type, so the statistics (they hold the data's values) are passed over
unread. The footers are compressed in chunks by the file's codec: none, zlib, Snappy and
zstd are read (zlib and zstd by the standard library, Snappy's block format here); LZ4 and
LZO are not, said (UnreadCodec), and the table is left unmeasured.
"""

import zlib
from compression import zstd
from dataclasses import dataclass

# The PostScript's length is the file's last byte, so the PostScript and that byte are at
# most 256 bytes.
POSTSCRIPT_MAX = 256

# CompressionKind.
_NONE, _ZLIB, _SNAPPY, _LZO, _LZ4, _ZSTD = 0, 1, 2, 3, 4, 5
_CODECS = {_LZO: "lzo", _LZ4: "lz4"}

# Wire types.
_VARINT, _I64, _LEN, _I32 = 0, 1, 2, 5


class NotOrc(ValueError):
    """The bytes are not an ORC file's tail or footer."""


class UnreadCodec(NotOrc):
    """The file is compressed by a codec not read here (LZ4, LZO)."""


@dataclass(frozen=True)
class PostScript:
    footer_length: int
    codec: int
    block: int  # the most bytes one compressed chunk holds, decompressed
    length: int  # the PostScript's own


@dataclass(frozen=True)
class Stripe:
    offset: int
    index_length: int
    data_length: int
    footer_length: int

    @property
    def footer_at(self) -> int:
        return self.offset + self.index_length + self.data_length


@dataclass(frozen=True)
class Footer:
    rows: int
    stripes: list[Stripe]
    # Each top-level field: its name and the column ids it spans [first, end).
    fields: list[tuple[str, int, int]]


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def varint(self) -> int:
        shift = value = 0
        while True:
            if self.at >= len(self.data):
                raise NotOrc("message ends early")
            b = self.data[self.at]
            self.at += 1
            value |= (b & 0x7F) << shift
            if not b & 0x80:
                return value
            shift += 7
            if shift > 70:
                raise NotOrc("varint too long")

    def take(self, n: int) -> bytes:
        if self.at + n > len(self.data):
            raise NotOrc("field past the message")
        value = self.data[self.at : self.at + n]
        self.at += n
        return value

    def fields(self):
        """Each field of the message: (number, wire type, value), a varint's as an int,
        a length-delimited one's as its bytes; a fixed one's is skipped (None)."""
        while self.at < len(self.data):
            key = self.varint()
            number, wire = key >> 3, key & 7
            if wire == _VARINT:
                yield number, wire, self.varint()
            elif wire == _LEN:
                yield number, wire, self.take(self.varint())
            elif wire in (_I64, _I32):
                self.take(8 if wire == _I64 else 4)
                yield number, wire, None
            else:
                raise NotOrc(f"unknown wire type {wire}")


def _uints(wire: int, value) -> list[int]:
    """A repeated uint32's values: packed (one length-delimited field) or not (one varint)."""
    if wire == _VARINT:
        return [value]
    r = _Reader(value)
    found = []
    while r.at < len(r.data):
        found.append(r.varint())
    return found


def postscript(tail: bytes) -> PostScript:
    """The PostScript, from the file's last bytes (at least POSTSCRIPT_MAX, or the file)."""
    if not tail:
        raise NotOrc("no tail")
    length = tail[-1]
    if length + 1 > len(tail):
        raise NotOrc("PostScript past the tail")
    footer_length = codec = block = 0
    magic = b""
    for number, _, value in _Reader(tail[-1 - length : -1]).fields():
        if number == 1:
            footer_length = value
        elif number == 2:
            codec = value
        elif number == 3:
            block = value
        elif number == 8000:
            magic = value
    if magic != b"ORC":
        raise NotOrc("no ORC magic")
    if codec in _CODECS:
        raise UnreadCodec(_CODECS[codec])
    if codec not in (_NONE, _ZLIB, _SNAPPY, _ZSTD):
        raise NotOrc(f"unknown codec {codec}")
    # 256 KiB: the block size a writer that does not say it uses.
    return PostScript(footer_length, codec, block or 256 * 1024, length)


def decompressed(data: bytes, ps: PostScript) -> bytes:
    """A footer's bytes as written: each chunk after its 3-byte header (its length, and
    whether it is stored as is), decompressed by the file's codec."""
    if ps.codec == _NONE:
        return data
    out = bytearray()
    at = 0
    while at < len(data):
        if at + 3 > len(data):
            raise NotOrc("chunk header past the footer")
        head = int.from_bytes(data[at : at + 3], "little")
        n, original = head >> 1, head & 1
        at += 3
        if at + n > len(data):
            raise NotOrc("chunk past the footer")
        chunk = data[at : at + n]
        at += n
        if original:
            out += chunk
            continue
        try:
            if ps.codec == _ZLIB:
                plain = zlib.decompressobj(-15).decompress(chunk, ps.block + 1)
            elif ps.codec == _ZSTD:
                plain = zstd.ZstdDecompressor().decompress(chunk, ps.block + 1)
            else:
                plain = snappy(chunk, ps.block)
        except (zlib.error, zstd.ZstdError) as error:
            raise NotOrc("chunk not decompressed") from error
        if len(plain) > ps.block:
            raise NotOrc("chunk over the block size")
        out += plain
    return bytes(out)


def snappy(src: bytes, limit: int) -> bytes:
    """A Snappy block decompressed (its format: the length decompressed, then literals and
    copies of what came before), at most `limit` bytes."""
    r = _Reader(src)
    size = r.varint()
    if size > limit:
        raise NotOrc("snappy block over the limit")
    out = bytearray()
    while r.at < len(src):
        tag = src[r.at]
        r.at += 1
        kind = tag & 3
        if kind == 0:  # a literal
            n = tag >> 2
            if n >= 60:
                n = int.from_bytes(r.take(n - 59), "little")
            out += r.take(n + 1)
            continue
        if kind == 1:
            n = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | r.take(1)[0]
        else:
            n = (tag >> 2) + 1
            offset = int.from_bytes(r.take(2 if kind == 2 else 4), "little")
        if not 0 < offset <= len(out) or len(out) + n > size:
            raise NotOrc("snappy copy out of bounds")
        start = len(out) - offset
        # A copy may overlap what it writes (a run): byte by byte where it does.
        if offset >= n:
            out += out[start : start + n]
        else:
            for i in range(n):
                out.append(out[start + i])
    if len(out) != size:
        raise NotOrc("snappy block of another length")
    return bytes(out)


def footer(raw: bytes, ps: PostScript) -> Footer:
    """The file's footer (`raw`, as stored): its rows, stripes and top-level fields."""
    rows = 0
    stripes: list[Stripe] = []
    types: list[tuple[list[int], list[str]]] = []
    for number, wire, value in _Reader(decompressed(raw, ps)).fields():
        if number == 3 and wire == _LEN:
            stripes.append(_stripe(value))
        elif number == 4 and wire == _LEN:
            types.append(_type(value))
        elif number == 6 and wire == _VARINT:
            rows = value
    if not types:
        raise NotOrc("no types")
    subtypes, names = types[0]
    if len(subtypes) != len(names):
        raise NotOrc("the root is no struct")
    ends = [*subtypes[1:], len(types)]
    return Footer(rows, stripes, list(zip(names, subtypes, ends, strict=True)))


def _stripe(data: bytes) -> Stripe:
    got = dict.fromkeys(range(1, 5), 0)
    for number, wire, value in _Reader(data).fields():
        if number in got and wire == _VARINT:
            got[number] = value
    return Stripe(got[1], got[2], got[3], got[4])


def _type(data: bytes) -> tuple[list[int], list[str]]:
    subtypes: list[int] = []
    names: list[str] = []
    for number, wire, value in _Reader(data).fields():
        if number == 2:
            subtypes += _uints(wire, value)
        elif number == 3 and wire == _LEN:
            names.append(value.decode("utf-8", "replace"))
    return subtypes, names


def streams(raw: bytes, ps: PostScript) -> dict[int, int]:
    """A stripe's footer (`raw`, as stored): each column id's bytes over its streams."""
    found: dict[int, int] = {}
    for number, wire, value in _Reader(decompressed(raw, ps)).fields():
        if number == 1 and wire == _LEN:
            column = length = 0
            for n, w, v in _Reader(value).fields():
                if n == 2 and w == _VARINT:
                    column = v
                elif n == 3 and w == _VARINT:
                    length = v
            found[column] = found.get(column, 0) + length
    return found


def column_bytes(file: Footer, read: list[dict[int, int]]) -> dict[str, int]:
    """Each top-level field's bytes over the stripes read (each `streams`' result): its
    own column's and its nested ones'. The root's (column 0) are no field's."""
    found: dict[str, int] = {}
    for name, first, end in file.fields:
        found[name] = sum(n for s in read for column, n in s.items() if first <= column < end)
    return found
