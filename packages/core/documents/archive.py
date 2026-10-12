"""Bounded OOXML input: inspect the archive before any Office parser opens it."""

import io
from zipfile import BadZipFile, ZipFile


def office_archive(data: bytes) -> ZipFile:
    from core.documents.prepare import UnsupportedDocument

    try:
        archive = ZipFile(io.BytesIO(data))
        entries = archive.infolist()
        if len(entries) > 10_000 or sum(e.file_size for e in entries) > 128 * 1024**2:
            raise UnsupportedDocument(
                "Office 문서의 압축 해제 크기 또는 항목 수가 상한을 넘었습니다."
            )
        for entry in entries:
            if entry.filename.endswith((".xml", ".rels")):
                content = archive.read(entry)
                if b"<!doctype" in content.lower() or b"<!entity" in content.lower():
                    raise UnsupportedDocument("외부 XML 정의를 포함한 문서는 읽을 수 없습니다.")
        return archive
    except (BadZipFile, OSError, ValueError) as error:
        if isinstance(error, UnsupportedDocument):
            raise
        raise UnsupportedDocument("Office 파일을 열 수 없습니다.") from error
