"""Read uploaded reference material as bounded, located text; never execute spreadsheet cells."""

import csv
from io import BytesIO, StringIO
from zipfile import ZipFile

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from pypdf import PdfReader

from application.knowledge.evaluation_import_models import (
    MAX_FILE_BYTES,
    ImportFile,
    ImportSource,
    SourceRow,
)

MAX_ROWS = 600
MAX_CHARS = 350_000


def read_source(file: ImportFile, data: bytes) -> ImportSource:
    if len(data) > MAX_FILE_BYTES or not data:
        raise ValueError("파일 크기를 확인하세요. 4 MiB 이하 파일을 사용합니다.")
    source = ImportSource(file_id=file.id, name=file.name, rows=[])
    size = 0

    def add(location: str, value: str) -> bool:
        nonlocal size
        if len(source.rows) >= MAX_ROWS or size + len(value) > MAX_CHARS:
            source.clipped = True
            return False
        if value.strip():
            clipped = len(value) > 16000
            source.rows.append(SourceRow(location=location, text=value[:16000], clipped=clipped))
            source.clipped |= clipped
            size += len(value)
        return True

    # A row is its cells, read as they are: which is the question, the verdict or the
    # executed SQL is the registration model's reading of the row (knoria_evaluator.agent
    # Desk.propose holds what it says to the row's cells), never its header's words.
    def cells(location: str, values: list[str]) -> bool:
        return add(location, " | ".join(values))

    if file.format in {"xlsx", "docx"}:
        with ZipFile(BytesIO(data)) as archive:
            if (
                len(archive.infolist()) > 2000
                or sum(i.file_size for i in archive.infolist()) > 40 * 1024**2
            ):
                raise ValueError(
                    "압축을 푼 파일이 너무 큽니다. 필요한 시트나 문단만 나누어 주세요."
                )
            for entry in archive.infolist():
                if entry.filename.endswith(".xml") and b"<!doctype" in archive.read(entry).lower():
                    raise ValueError("외부 정의를 포함한 문서는 읽을 수 없습니다.")
    if file.format == "xlsx":
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in workbook:
                # Some producers incorrectly report a single-cell used range.
                sheet.reset_dimensions()
                for number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    if number > 10000:
                        source.clipped = True
                        break
                    values = ["" if value is None else str(value) for value in row[:100]]
                    if not any(cell.strip() for cell in values):
                        continue
                    if not cells(f"{sheet.title}!{number}", values):
                        break
        finally:
            workbook.close()
    elif file.format == "docx":
        document = Document(BytesIO(data))
        for i, block in enumerate(document.iter_inner_content(), 1):
            if isinstance(block, Paragraph):
                if not add(f"paragraph {i}", block.text):
                    break
            elif isinstance(block, Table):
                for r, row in enumerate(block.rows, 1):
                    if not any(cell.text.strip() for cell in row.cells):
                        continue
                    if not cells(f"table {i}, row {r}", [cell.text for cell in row.cells]):
                        break
    elif file.format == "pdf":
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("암호를 해제한 PDF를 사용하세요.")
        source.pages = len(reader.pages)
        if source.pages > 30:
            raise ValueError("PDF는 30페이지씩 나누어 주세요.")
        for p, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if len(text.strip()) < 40:
                source.vision = True
                text = "[image page: inspect the attached document]"
            add(f"page {p}", text)
    else:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp949")
        if file.format in {"csv", "tsv"}:
            for i, row in enumerate(
                csv.reader(StringIO(text), delimiter="\t" if file.format == "tsv" else ","), 1
            ):
                if not any(cell.strip() for cell in row):
                    continue
                if not cells(f"row {i}", row[:100]):
                    break
        else:
            for i, line in enumerate(text.splitlines(), 1):
                if not add(f"line {i}", line):
                    break
    if not source.rows:
        raise ValueError("읽을 수 있는 질문이나 표가 없습니다. 파일 내용을 확인하세요.")
    return source
