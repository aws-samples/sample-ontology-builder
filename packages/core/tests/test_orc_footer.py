"""An ORC file's tail and stripe footers read for each top-level field's bytes on disk
(analysis/orc_footer.py): checked against what Arrow, which wrote the file, says of it (its
rows, stripes, codec, footer and content lengths), and against the stripes' own lengths
(every stream of a stripe, the root's too, is its index and data). Arrow does not say a
stream's length; that sum to the byte is the check of each."""

from contextlib import suppress
from hashlib import sha256
from pathlib import Path

import pyarrow as pa
import pyarrow.orc as orc
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from knoria_core.analysis.orc_footer import (
    POSTSCRIPT_MAX,
    NotOrc,
    PostScript,
    UnreadCodec,
    column_bytes,
    footer,
    postscript,
    snappy,
    streams,
)

ROWS = 20000


def _written(tmp_path: Path, codec: str) -> bytes:
    path = tmp_path / f"t-{codec}.orc"
    table = pa.table(
        {
            "ref": list(range(ROWS)),
            # Hex digests: little a codec takes, so every codec's file has several stripes.
            "label": [sha256(str(i).encode()).hexdigest() for i in range(ROWS)],
            "pair": [{"p": i, "q": str(i % 7)} for i in range(ROWS)],
            "flag": [i % 2 == 0 for i in range(ROWS)],
        }
    )
    orc.write_table(table, path, compression=codec, stripe_size=64 * 1024)
    return path.read_bytes()


def _read(data: bytes):
    ps = postscript(data[-POSTSCRIPT_MAX:])
    end = len(data) - ps.length - 1
    file = footer(data[end - ps.footer_length : end], ps)
    read = [streams(data[s.footer_at : s.footer_at + s.footer_length], ps) for s in file.stripes]
    return ps, file, read


@pytest.mark.parametrize("codec", ["uncompressed", "zlib", "snappy", "zstd"])
def test_each_field_s_bytes_are_its_streams_over_the_stripes_the_footer_arrow_wrote_says(
    tmp_path, codec
):
    data = _written(tmp_path, codec)
    ps, file, read = _read(data)
    if codec != "uncompressed":
        # The footers are compressed (no chunk stored as is): the codec is what is read.
        end = len(data) - ps.length - 1
        assert not data[end - ps.footer_length] & 1
    said = orc.ORCFile(pa.BufferReader(data))
    assert (file.rows, len(file.stripes)) == (said.nrows, said.nstripes)
    assert len(file.stripes) > 1
    # The PostScript as Arrow reads it: the codec, its block, the footer's and its own length.
    names = {0: "UNCOMPRESSED", 1: "ZLIB", 2: "SNAPPY", 5: "ZSTD"}
    assert (names[ps.codec], ps.block, ps.footer_length, ps.length) == (
        said.compression, said.compression_size, said.file_footer_length,
        said.file_postscript_length,
    )  # fmt: skip
    # The stripes, each footer at its index and data, end where the content does (after the
    # file's 3-byte header), one after another.
    assert file.stripes[0].offset == 3
    for one, next_ in zip(file.stripes, file.stripes[1:], strict=False):
        assert one.footer_at + one.footer_length == next_.offset
    last = file.stripes[-1]
    assert last.footer_at + last.footer_length == 3 + said.content_length
    # Every stream of a stripe is in its index and data, to the byte.
    assert [sum(s.values()) for s in read] == [s.index_length + s.data_length for s in file.stripes]
    # A nested field spans its own column id and its children's (preorder).
    assert file.fields == [("ref", 1, 2), ("label", 2, 3), ("pair", 3, 6), ("flag", 6, 7)]
    found = column_bytes(file, read)
    root = sum(s.get(0, 0) for s in read)
    assert sum(found.values()) + root == sum(s.index_length + s.data_length for s in file.stripes)
    assert all(n > 0 for n in found.values())
    assert found["label"] > found["ref"] > found["flag"]


def test_a_codec_not_read_is_said_by_name(tmp_path):
    with pytest.raises(UnreadCodec, match="lz4"):
        postscript(_written(tmp_path, "lz4")[-POSTSCRIPT_MAX:])


def test_a_tail_that_is_no_orc_file_s_is_said():
    with pytest.raises(NotOrc):
        postscript(b"\x00" * 16)
    with pytest.raises(NotOrc):
        postscript(b"\x05\x08\x01PAR1")  # a PostScript's length past the tail


def test_a_snappy_block_is_decompressed_and_a_bad_one_said():
    # 8 bytes: the literal "abc", then a copy of 5 from 1 back (a run of its last byte).
    assert snappy(b"\x08\x08abc\x05\x01", 64) == b"abcccccc"
    with pytest.raises(NotOrc):
        snappy(b"\x08\x08abc\x05\x09", 64)  # a copy from before the start
    with pytest.raises(NotOrc):
        snappy(b"\x08\x08abc", 64)  # shorter than it says
    with pytest.raises(NotOrc, match="limit"):
        snappy(b"\x80\x01", 64)  # longer than a chunk may be, refused before decoding


@settings(max_examples=300, deadline=None)
@given(data=st.binary(max_size=600), codec=st.sampled_from([0, 1, 2, 5]))
def test_any_bytes_as_a_footer_end_in_its_result_or_the_coded_error(data, codec):
    """Untrusted bytes: random ones, read as a footer or a stripe's, never hang, read out
    of bounds or raise other than NotOrc."""
    ps = PostScript(footer_length=len(data), codec=codec, block=4096, length=0)
    for read in (footer, streams):
        with suppress(NotOrc):
            read(data, ps)
    with suppress(NotOrc):
        postscript(data)


@settings(max_examples=50, deadline=None)
@given(
    cut=st.integers(min_value=0, max_value=10**6), codec=st.sampled_from(["zlib", "snappy", "zstd"])
)
def test_a_real_footer_cut_short_or_bit_flipped_ends_in_the_coded_error_or_its_result(
    tmp_path_factory, cut, codec
):
    data = _cached(tmp_path_factory, codec)
    ps = postscript(data[-POSTSCRIPT_MAX:])
    end = len(data) - ps.length - 1
    raw = data[end - ps.footer_length : end]
    for broken in (raw[: cut % len(raw)], _flipped(raw, cut)):
        with suppress(NotOrc):
            footer(broken, ps)


_FILES: dict[str, bytes] = {}


def _cached(factory, codec: str) -> bytes:
    if codec not in _FILES:
        _FILES[codec] = _written(factory.mktemp(codec), codec)
    return _FILES[codec]


def _flipped(raw: bytes, at: int) -> bytes:
    i = at % len(raw)
    return raw[:i] + bytes([raw[i] ^ (1 << (at % 8))]) + raw[i + 1 :]
