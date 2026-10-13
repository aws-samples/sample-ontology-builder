"""Bounded document bundles: preserve paths and evidence, infer units from structure."""

import csv
import hashlib
import io
import json
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import urlparse

import yaml
from yaml.events import AliasEvent

MAX_FILES = 5000
MAX_BYTES = 256 * 1024**2
MAX_FILE_BYTES = 32 * 1024**2
MAX_ARCHIVE_BYTES = 128 * 1024**2
CASE_MEDIA = "application/vnd.knoria.case+json"
TEXT_TYPES = {
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".html": "text/html",
    ".htm": "text/html",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".doc": "application/msword",
    ".ppt": "application/vnd.ms-powerpoint",
    ".xls": "application/vnd.ms-excel",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".csv": "text/csv",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
}


def path_of(value: str) -> str:
    path = unicodedata.normalize("NFC", value.replace("\\", "/"))
    parts = path.split("/")
    if (
        not path
        or len(path) > 1000
        or path.startswith("/")
        or any(p in {"", ".", ".."} for p in parts)
        or ":" in parts[0]
        or any(ord(c) < 32 for c in path)
    ):
        raise ValueError("Invalid bundle path")
    return path


class LimitedLoader(yaml.SafeLoader):
    def __init__(self, stream):
        super().__init__(stream)
        self.nodes = 0

    def compose_node(self, parent, index):
        self.nodes += 1
        if self.nodes > 100_000 or self.check_event(AliasEvent):
            raise ValueError("YAML aliases or excessive structure are not supported")
        return super().compose_node(parent, index)


def yaml_object(text: str) -> dict:
    try:
        value = yaml.load(text, Loader=LimitedLoader)
    except (yaml.YAMLError, RecursionError) as error:
        raise ValueError("Cannot read YAML structure") from error
    return value if isinstance(value, dict) else {}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Unit:
    path: str
    data: bytes
    media_type: str
    title: str = ""
    metadata: dict = field(default_factory=dict)
    inputs: list[str] = field(default_factory=list)

    @property
    def sha256(self) -> str:
        # Interpretation metadata changing matters even when the body is unchanged.
        return digest(self.data + json.dumps(self.metadata, sort_keys=True, default=str).encode())


@dataclass
class Bundle:
    files: dict[str, bytes]
    units: list[Unit]
    skipped: list[dict[str, str]]
    warnings: list[str]
    tables: list[dict]


# A ZIP's central directory, at most: every entry it may list (MAX_FILES * 3) with a
# path of its longest and room for extra fields. ZipFile reads the whole directory into
# objects before any entry is looked at: an archive of 128 MiB of empty entries would be
# millions of them.
MAX_DIRECTORY_BYTES = MAX_FILES * 3 * 1536
# Bit 11 of an entry's flags: its name is UTF-8. Without it the name is the archiver's
# code page: CP437 by the format, though Korean Windows writes CP949 and macOS UTF-8.
_UTF8_NAME = 0x800


def _directory_size(body: bytes) -> int:
    """The central directory's size its end record states (the last 64 KiB hold it)."""
    tail = body[-(65535 + 22) :]
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < 22:
        raise ValueError("Cannot read ZIP archive")
    entries, size = struct.unpack("<HI", tail[at + 10 : at + 16])
    if entries == 0xFFFF or size == 0xFFFFFFFF:
        # ZIP64: never needed within these bounds, and its own record would be read.
        raise ValueError("ZIP64 archives are not supported; split the archive")
    return int(size)


def _name(item: zipfile.ZipInfo) -> str:
    """An entry's name as its archiver wrote it."""
    if item.flag_bits & _UTF8_NAME:
        return item.filename
    raw = item.filename.encode("cp437")
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return item.filename


def unpack(data: bytes) -> tuple[dict[str, bytes], list[dict[str, str]]]:
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ValueError("Archive exceeds 128 MiB")
    files: dict[str, bytes] = {}
    skipped: list[dict[str, str]] = []
    expanded = 0
    entries = 0

    def read_archive(body: bytes, depth: int, parent: str = "") -> None:
        nonlocal expanded, entries
        if _directory_size(body) > MAX_DIRECTORY_BYTES:
            raise ValueError("Too many archive entries")
        try:
            archive = zipfile.ZipFile(io.BytesIO(body))
        except zipfile.BadZipFile as error:
            raise ValueError("Cannot read ZIP archive") from error
        with archive:
            for item in archive.infolist():
                if item.is_dir():
                    continue
                entries += 1
                if entries > MAX_FILES * 3:
                    raise ValueError("Too many archive entries")
                path = path_of(_name(item))
                if depth and str(PurePosixPath(parent).parent) != ".":
                    path = path_of(str(PurePosixPath(parent).parent / path))
                if any(part.startswith(".") or part == "__MACOSX" for part in path.split("/")):
                    skipped.append({"path": path, "reason": "hidden"})
                    continue
                if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                    raise ValueError("Links and encrypted ZIP entries are not supported")
                if item.file_size > MAX_FILE_BYTES or item.file_size > max(
                    1_000_000, item.compress_size * 200
                ):
                    raise ValueError("Archive entry exceeds its expansion bound")
                expanded += item.file_size
                if expanded > MAX_BYTES:
                    raise ValueError("Expanded archive exceeds 256 MiB")
                try:
                    content = archive.read(item)
                except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as error:
                    # A bad CRC, a size other than declared, or a method not supported.
                    raise ValueError(f"Cannot read archive entry: {path}") from error
                if path.lower().endswith(".zip"):
                    if depth >= 1:
                        skipped.append({"path": path, "reason": "nested_archive"})
                        continue
                    read_archive(content, depth + 1, path)
                    skipped.append({"path": path, "reason": "archive_expanded"})
                    continue
                previous = files.get(path)
                if previous is not None:
                    if previous != content:
                        raise ValueError(f"Different files occupy the same path: {path}")
                    skipped.append({"path": path, "reason": "duplicate_archive_member"})
                else:
                    files[path] = content
                    if len(files) > MAX_FILES:
                        raise ValueError("A bundle may contain at most 5000 files")

    read_archive(data, 0)
    return files, skipped


def frontmatter(data: bytes) -> tuple[dict, str]:
    # As the Markdown reading decodes it (core.documents.prepare): one file of another
    # encoding is read with replacements, not refused with its whole bundle.
    text = data.decode("utf-8-sig", errors="replace")
    match = re.match(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", text, re.S)
    if not match:
        return {}, text
    if len(match[1]) > 128_000:
        raise ValueError("Front matter is too large")
    return yaml_object(match[1]), text[match.end() :]


def metadata_of(path: str, data: bytes, declared: dict) -> dict:
    head = frontmatter(data)[0] if path.endswith(".md") else {}
    parts = PurePosixPath(path).parts
    metadata = {
        "title": declared.get("title") or head.get("title") or PurePosixPath(path).stem,
        "product": declared.get("serviceGroup")
        or head.get("serviceGroup")
        or (parts[1] if len(parts) > 2 else ""),
        "audience": parts[0] if parts[0] in {"admin", "dev", "partner"} else "",
        "document_type": declared.get("docType") or head.get("type") or "article",
        "source_url": declared.get("sourceUrl") or "",
        "modified": str(declared.get("lastmod") or head.get("lastmod") or ""),
        "date": str(declared.get("date") or head.get("date") or ""),
        "description": declared.get("description") or head.get("description") or "",
        "aliases": [a for a in head.get("aliases", []) if isinstance(a, str) and a.strip()]
        if isinstance(head.get("aliases"), list)
        else [],
        "api_spec": declared.get("apiSpec") or "",
        "synthetic": "synthetic" in path.lower(),
        "referenced_media": bool(re.search(rb"(?:!\[[^\]]*\]\(|<img\b|image-block)", data))
        if path.endswith((".md", ".html"))
        else False,
    }
    if metadata["source_url"] and urlparse(str(metadata["source_url"])).scheme not in {
        "https",
        "http",
    }:
        raise ValueError("Document source URL must be HTTP(S)")
    # Do not preserve unbounded template configuration as document context.
    return json.loads(json.dumps(metadata, default=str))


def csv_text(data: bytes) -> str:
    """A CSV's text: UTF-8 (a BOM or none), else CP949, as Excel saves one in Korean."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return data.decode("cp949")
        except UnicodeDecodeError as error:
            raise ValueError("CSV is neither UTF-8 nor CP949 text") from error


def csv_rows(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("CSV exceeds file bound")
    reader = csv.DictReader(io.StringIO(csv_text(data), newline=""))
    try:
        fields = reader.fieldnames or []
        if not fields or len(fields) > 256 or len(set(fields)) != len(fields):
            raise ValueError("CSV requires unique named columns")
        rows = []
        for row in reader:
            if len(rows) >= 100_000 or None in row or any(v is None for v in row.values()):
                raise ValueError("CSV row shape or count exceeds its bound")
            rows.append(row)
    except csv.Error as error:  # a field past csv's limit, a NUL, a broken quote
        raise ValueError(f"Cannot read CSV: {error}") from error
    return fields, rows


def case_units(
    files: dict[str, bytes],
) -> tuple[list[Unit], set[str], list[dict], list[str]]:
    # Detect a relational export by its columns, not a vendor folder name.
    csvs: dict[str, tuple[list[str], list[dict[str, str]]]] = {}
    unread: list[str] = []
    for p, b in files.items():
        if p.lower().endswith(".csv") and PurePosixPath(p).name != "_manifest.csv":
            try:
                csvs[p] = csv_rows(b)
            except ValueError as error:
                # Not a table to calculate from, nor one of a case export: still a file.
                unread.append(f"{p}: {error}")
    cases = [
        p
        for p, (cols, _) in csvs.items()
        if {"Case__r.CaseNumber", "Case__r.Subject", "Case__r.Description__c"} <= set(cols)
    ]
    comments = [
        p
        for p, (cols, _) in csvs.items()
        if {"Case__r.CaseNumber", "CommentBody__c", "CreatedDate", "Id"} <= set(cols)
    ]
    units: list[Unit] = []
    used: set[str] = set()
    tables = [
        {"path": p, "columns": cols, "rows": len(rows), "sha256": digest(files[p])}
        for p, (cols, rows) in csvs.items()
    ]
    for case_path in cases:
        parent = PurePosixPath(case_path).parent
        related = [p for p in comments if PurePosixPath(p).parent == parent]
        summaries = [
            p
            for p, (cols, _) in csvs.items()
            if PurePosixPath(p).parent == parent and {"CaseNumber", "SourceRecordId"} <= set(cols)
        ]
        if len(related) != 1 or len(summaries) > 1:
            raise ValueError("Case export requires one unambiguous comments table per folder")
        comment_path = related[0]
        by_id: dict[str, tuple[int, dict]] = {}
        for row_number, row in enumerate(csvs[case_path][1], 2):
            key = row["Case__r.CaseNumber"].strip()
            if not key or key in by_id:
                raise ValueError("Case numbers must be unique and nonempty")
            by_id[key] = (row_number, row)
        attached: dict[str, list[dict]] = {k: [] for k in by_id}
        comment_ids = set()
        for row_number, row in enumerate(csvs[comment_path][1], 2):
            if not row["Id"] or row["Id"] in comment_ids:
                raise ValueError("Comment IDs must be unique and nonempty")
            comment_ids.add(row["Id"])
            key = row["Case__r.CaseNumber"].strip()
            if key not in by_id:
                raise ValueError("A comment refers to a case outside this export")
            attached[key].append({"row": row_number, "values": row})
        summary_rows = {}
        if summaries:
            for row_number, row in enumerate(csvs[summaries[0]][1], 2):
                key = row["CaseNumber"].strip()
                if key not in by_id or key in summary_rows:
                    raise ValueError("Summary case numbers do not match the cases table")
                summary_rows[key] = {"row": row_number, "values": row}
        inputs = [case_path, comment_path, *summaries]
        used.update(inputs)
        for key, (row_number, row) in by_id.items():
            events = sorted(
                attached[key],
                key=lambda item: (item["values"]["CreatedDate"], item["values"]["Id"], item["row"]),
            )
            body = {
                "case_number": key,
                "case": {"row": row_number, "values": row},
                "comments": events,
                "summary": summary_rows.get(key),
                "sources": {p: digest(files[p]) for p in inputs},
                "case_file": case_path,
                "comments_file": comment_path,
                "summary_file": summaries[0] if summaries else "",
            }
            unit_path = str(parent / "cases" / (re.sub(r"[^a-zA-Z0-9_-]", "_", key) + ".case.json"))
            metadata = {
                "title": row["Case__r.Subject"],
                "product": row.get("Case__r.Category__c", ""),
                "document_type": "support_case",
                "synthetic": any("synthetic" in p.lower() for p in inputs),
                "case_number": key,
                "source_record_id": summary_rows.get(key, {})
                .get("values", {})
                .get("SourceRecordId", ""),
            }
            units.append(
                Unit(
                    unit_path,
                    json.dumps(body, ensure_ascii=False).encode(),
                    CASE_MEDIA,
                    str(metadata["title"]),
                    metadata,
                    inputs,
                )
            )
    return units, used, tables, [f"CSV not read as a table: {u}" for u in unread]


def inspect(data: bytes) -> Bundle:
    files, skipped = unpack(data)
    # A folder picker includes its root; manifests commonly refer to paths beneath it.
    roots = {p.split("/")[0] for p in files}
    if len(roots) == 1 and all("/" in p for p in files):
        root = next(iter(roots))
        # Preserve meaningful site audience roots when a single audience is uploaded.
        if root not in {"admin", "dev", "partner"}:
            files = {p.split("/", 1)[1]: b for p, b in files.items()}
    declared: dict[str, dict] = {}
    for p, body in files.items():
        if PurePosixPath(p).name != "_manifest.csv":
            continue
        _, rows = csv_rows(body)
        for row in rows:
            if "file" not in row:
                continue
            target = path_of(row["file"])
            if target not in files:
                alternate = str(PurePosixPath(p).parent / target)
                if alternate in files:
                    target = alternate
                else:
                    raise ValueError(f"Manifest refers to missing file: {target}")
            if target in declared and declared[target] != row:
                raise ValueError(f"Conflicting metadata for {target}")
            declared[target] = row
    units, used, tables, warnings = case_units(files)
    for path, body in sorted(files.items()):
        if path in used:
            continue
        name = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        if name == "_manifest.csv" or (
            name.lower() == "readme.md" and declared and path not in declared
        ):
            skipped.append({"path": path, "reason": "catalog_metadata"})
            continue
        media = TEXT_TYPES.get(suffix)
        if not media:
            skipped.append({"path": path, "reason": "unsupported"})
            continue
        if suffix in {".md", ".txt", ".html", ".htm"} and not body.strip():
            skipped.append({"path": path, "reason": "empty_document"})
            continue
        metadata = metadata_of(path, body, declared.get(path, {}))
        if suffix in {".yaml", ".yml"}:
            try:
                spec = yaml_object(body.decode("utf-8-sig"))
            except ValueError:
                skipped.append({"path": path, "reason": "unreadable_yaml"})
                continue
            if not (spec.get("openapi") or spec.get("swagger")):
                skipped.append({"path": path, "reason": "configuration"})
                continue
            metadata.update(
                document_type="api_spec",
                title=spec.get("info", {}).get("title", name),
                api_version=str(spec.get("info", {}).get("version", "")),
            )
        units.append(Unit(path, body, media, str(metadata["title"]), metadata, [path]))
    if any(
        re.search(rb"(?:!\[[^\]]*\]\(|<img\b|image-block)", u.data)
        for u in units
        if u.media_type in {"text/markdown", "text/html"}
    ):
        warnings.append(
            "Referenced images are not fetched automatically; missing assets remain unverified."
        )
    if len(units) > MAX_FILES or len({u.path for u in units}) != len(units):
        raise ValueError("Bundle unit count or identity is invalid")
    if not units:
        raise ValueError("No analyzable documents in this bundle")
    return Bundle(files, units, skipped, warnings, tables)
