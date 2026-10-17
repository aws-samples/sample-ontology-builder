"""One upload object composed in S3 from ordered source objects (application.projects.
file_attach's Composer): an operator's collection of several files, as one JSON Lines file.

S3 concatenates server side (UploadPartCopy) what is large; what is small, a piece's first
and last bytes and every gzip piece (decompressed: a gzip member and plain text are not
mixed in one object) pass through memory, in parts of at least S3's 5 MiB. Each piece ends
in a newline, so no record runs into the next piece's first; a UTF-8 BOM opening a piece is
dropped, since only the file's first one is read as one."""

import gzip
from typing import Any

import boto3

from application.projects.file_attach import ComposeFailed, SourcePiece

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {"S3Composer": ("worker",), "_Run": ("worker",)}

MIN_PART = 5 * 1024**2  # S3's least part, every part but the last
BUFFERED_PART = 16 * 1024**2  # a part sent from memory
COPY_PART = 1024**3  # a server-side copy's part at most (S3 allows 5 GiB)
SMALL = 32 * 1024**2  # a piece this size or less is read whole, not copied
HEAD = 64 * 1024  # a piece's first bytes read: gzip, BOM, an array's `[`
BOM = b"\xef\xbb\xbf"


class S3Composer:
    def __init__(self, bucket: str, *, small: int = SMALL, client: Any = None) -> None:
        self._bucket = bucket
        self._small = max(small, 3 * MIN_PART)  # a copy then holds 5 MiB at least
        self._s3 = client or boto3.client("s3")

    def compose(self, pieces: list[SourcePiece], key: str, limit: int) -> int:
        """The pieces, in order, written as `key` in our bucket; its size. Refused (and no
        object left) when they hold more than `limit` bytes, decompressed."""
        upload = self._s3.create_multipart_upload(Bucket=self._bucket, Key=key)["UploadId"]
        run = _Run(self._s3, self._bucket, key, upload, limit)
        try:
            for piece in pieces:
                self._piece(run, piece, several=len(pieces) > 1)
            run.flush()
            if not run.parts:
                raise ComposeFailed("the pieces hold no bytes")
            self._s3.complete_multipart_upload(
                Bucket=self._bucket, Key=key, UploadId=upload, MultipartUpload={"Parts": run.parts}
            )
        except BaseException:
            self._s3.abort_multipart_upload(Bucket=self._bucket, Key=key, UploadId=upload)
            raise
        return run.total

    def _piece(self, run: _Run, piece: SourcePiece, *, several: bool) -> None:
        found = self._s3.head_object(Bucket=piece.bucket, Key=piece.key)
        if found["ContentLength"] != piece.size:
            raise ComposeFailed(f"{piece.key}: {found['ContentLength']} bytes, not {piece.size}")
        if not piece.size:
            return
        etag = found["ETag"]
        head = self._range(piece, etag, 0, min(piece.size, HEAD))
        if head[:2] == b"\x1f\x8b":
            self._inflated(run, piece, etag, several)
            return
        start = len(BOM) if head.startswith(BOM) else 0
        if several and head[start:].lstrip()[:1] == b"[":
            raise ComposeFailed(f"{piece.key}: a JSON array is not joined to another file")
        if piece.size <= self._small:
            run.add(
                head[start:] if piece.size <= HEAD else self._range(piece, etag, start, piece.size)
            )
        else:
            if run.buffered and len(run.buffered) < MIN_PART:
                # What memory holds goes out as a part of its own: topped up from here.
                more = MIN_PART - len(run.buffered)
                run.add(self._range(piece, etag, start, start + more))
                start += more
            run.flush()
            last = piece.size - 1  # read, to see the newline: copied, it could not be
            count = -(-(last - start) // COPY_PART)
            step = -(-(last - start) // count)
            for begin in range(start, last, step):
                run.copy(piece, etag, begin, min(begin + step, last))
            run.add(self._range(piece, etag, last, piece.size))
        run.end_line()

    def _inflated(self, run: _Run, piece: SourcePiece, etag: str, several: bool) -> None:
        body = self._s3.get_object(Bucket=piece.bucket, Key=piece.key, IfMatch=etag)["Body"]
        first = True
        # GzipFile reads every member of a multi-member file, as gunzip does.
        with gzip.GzipFile(fileobj=body) as inflated:
            while chunk := inflated.read(BUFFERED_PART):
                if first:
                    chunk = chunk.removeprefix(BOM)
                    if several and chunk.lstrip()[:1] == b"[":
                        raise ComposeFailed(
                            f"{piece.key}: a JSON array is not joined to another file"
                        )
                    first = False
                run.add(chunk)
        run.end_line()

    def _range(self, piece: SourcePiece, etag: str, start: int, end: int) -> bytes:
        """Bytes [start, end) of the piece, as it was when its size was checked."""
        got = self._s3.get_object(
            Bucket=piece.bucket, Key=piece.key, Range=f"bytes={start}-{end - 1}", IfMatch=etag
        )
        data: bytes = got["Body"].read()
        return data


class _Run:
    """One multipart upload's parts, in order: copied ones, and those sent from memory."""

    def __init__(self, s3: Any, bucket: str, key: str, upload: str, limit: int) -> None:
        self._s3, self._bucket, self._key, self._upload = s3, bucket, key, upload
        self._limit = limit
        self.parts: list[dict[str, Any]] = []
        self.buffered = bytearray()
        self.total = 0
        self._last = b"\n"

    def _counted(self, size: int) -> None:
        self.total += size
        if self.total > self._limit:
            raise ComposeFailed(f"over {self._limit} bytes")

    def add(self, data: bytes) -> None:
        if not data:
            return
        self._counted(len(data))
        self.buffered += data
        self._last = data[-1:]
        while len(self.buffered) >= BUFFERED_PART:
            self._send(bytes(self.buffered[:BUFFERED_PART]))
            del self.buffered[:BUFFERED_PART]

    def end_line(self) -> None:
        if self._last != b"\n":
            self.add(b"\n")

    def flush(self) -> None:
        if self.buffered:
            self._send(bytes(self.buffered))
            self.buffered.clear()

    def _send(self, body: bytes) -> None:
        number = len(self.parts) + 1
        put = self._s3.upload_part(
            Bucket=self._bucket, Key=self._key, UploadId=self._upload, PartNumber=number, Body=body
        )
        self.parts.append({"PartNumber": number, "ETag": put["ETag"]})

    def copy(self, piece: SourcePiece, etag: str, start: int, end: int) -> None:
        """Bytes [start, end) of the piece, copied by S3 as the next part."""
        assert not self.buffered
        self._counted(end - start)
        number = len(self.parts) + 1
        copied = self._s3.upload_part_copy(
            Bucket=self._bucket,
            Key=self._key,
            UploadId=self._upload,
            PartNumber=number,
            CopySource={"Bucket": piece.bucket, "Key": piece.key},
            CopySourceIfMatch=etag,
            CopySourceRange=f"bytes={start}-{end - 1}",
        )
        self.parts.append({"PartNumber": number, "ETag": copied["CopyPartResult"]["ETag"]})
        self._last = b"?"  # the piece's last byte is read after its copy
