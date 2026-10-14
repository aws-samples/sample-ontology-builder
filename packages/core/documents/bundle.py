"""A folder of documents as it was uploaded, one file at a time: its paths kept as the
folder's structure, its manifests and tables found by what they contain.

No folder, file or column name means anything by itself. A path is where a file was;
the screens show it as a tree. A CSV or JSON file whose column (or key) holds the paths of
the folder's own files is a manifest: its other columns become those files' metadata,
whatever they are called. YAML front matter is a Markdown file's own metadata. Archives
are not opened: a person unpacks one and uploads the folder.
"""

import csv
import hashlib
import io
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from math import ceil
from pathlib import PurePosixPath
from typing import Any

import yaml
from yaml.events import AliasEvent

# Files one import may list, and the most one file may be (each is uploaded on its own,
# its length signed into its upload link: adapters.persistence.document_store).
MAX_FILES = 5000
MAX_FILE_BYTES = 500 * 1024**2
# A file read whole to learn what it is (its front matter, whether it lists the folder's
# files, whether an API specification): larger ones are taken by their type alone.
INSPECT_BYTES = 32 * 1024**2
# A CSV the model also reads as a document, its rows as text. One past it is kept as a
# table for calculation only: its rows would be more pages than a document may have
# (document_pipeline.MOST_PAGES of prepare.MAX_SECTION_CHARS).
TABLE_DOCUMENT_BYTES = 1024**2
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
# Read only to find a manifest in it; never a document of its own.
LISTING_TYPES = {".json"}
# Never opened: unpacked by the person, the folder uploaded instead.
ARCHIVES = {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".jar"}
# A document's free-form metadata: string keys and values, bounded.
METADATA_KEYS = 40
METADATA_KEY_CHARS = 80
METADATA_VALUE_CHARS = 1000
METADATA_BYTES = 8 * 1024
# A manifest's path column: at least this share of its filled values are the folder's files.
MANIFEST_SHARE = 0.9
_IMAGE_REFERENCE = re.compile(rb"(?:!\[[^\]]*\]\(|<img\b)")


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


def suffix_of(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


# The listing: what a person picked, before any file is uploaded.


@dataclass(frozen=True)
class Listed:
    path: str
    size: int


@dataclass
class Listing:
    files: list[Listed]
    skipped: list[dict[str, str]]


def listing(entries: list[tuple[str, int]]) -> Listing:
    """The files of a picked folder to upload, each by its path in the folder, and those
    not uploaded with why. A folder picker names the folder itself first; that shared
    root is not part of any path."""
    if not entries:
        raise ValueError("Choose a folder with files")
    if len(entries) > MAX_FILES:
        raise ValueError(f"A collection may list at most {MAX_FILES} files")
    paths = []
    for raw, size in entries:
        try:
            paths.append((path_of(raw), size))
        except ValueError as error:
            raise ValueError(f"Invalid file path: {raw[:200]}") from error
    roots = {p.split("/", 1)[0] for p, _ in paths}
    if len(roots) == 1 and all("/" in p for p, _ in paths):
        paths = [(p.split("/", 1)[1], size) for p, size in paths]
    if len({p for p, _ in paths}) != len(paths):
        raise ValueError("Two files have the same path")
    files, skipped = [], []
    for path, size in sorted(paths):
        if type(size) is not int or size < 0:
            raise ValueError(f"Invalid file size: {path}")
        suffix = suffix_of(path)
        if any(part.startswith(".") or part == "__MACOSX" for part in path.split("/")):
            skipped.append({"path": path, "reason": "hidden"})
        elif suffix in ARCHIVES:
            skipped.append({"path": path, "reason": "archive"})
        elif size > MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": "too_large"})
        elif suffix not in TEXT_TYPES and suffix not in LISTING_TYPES:
            skipped.append({"path": path, "reason": "unsupported"})
        else:
            files.append(Listed(path, size))
    if not files:
        raise ValueError("No file in this folder can be read")
    return Listing(files, skipped)


# Inspection: the uploaded files, each read whole only when it is small.


@dataclass(frozen=True)
class Stored:
    """A file of the folder as it was uploaded: its path, size and content digest."""

    path: str
    size: int
    sha256: str


Read = Callable[[str], bytes]


@dataclass
class Unit:
    path: str
    media_type: str
    file_sha256: str
    size: int
    title: str = ""
    document_type: str = "document"
    metadata: dict[str, str] = field(default_factory=dict)
    referenced_media: bool = False

    @property
    def sha256(self) -> str:
        # What the document is read from: its bytes and what it is said to be. Metadata
        # changing matters even when the body is unchanged.
        said = {
            "title": self.title,
            "document_type": self.document_type,
            "metadata": self.metadata,
        }
        return digest((self.file_sha256 + "\n" + json.dumps(said, sort_keys=True)).encode())


@dataclass
class Bundle:
    units: list[Unit]
    skipped: list[dict[str, str]]
    warnings: list[str]
    # The CSV files kept as tables (their rows read for calculation), manifests included.
    tables: list[str]
    manifests: list[str]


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


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if value is None:
        return ""
    if isinstance(value, list) and all(
        isinstance(v, str | int | float | bool | date) or v is None for v in value
    ):
        return ", ".join(t for v in value if (t := _text(v)))
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def bounded(values: dict[Any, Any]) -> dict[str, str]:
    """Free-form metadata as strings, bounded: the keys first given kept, each value cut
    to its length, nothing empty and nothing past the whole's size."""
    kept: dict[str, str] = {}
    size = 2
    for key, value in values.items():
        name = " ".join(str(key).split())[:METADATA_KEY_CHARS]
        text = _text(value)
        if len(text) > METADATA_VALUE_CHARS:
            text = text[: METADATA_VALUE_CHARS - 1] + "…"
        if not name or not text or name in kept:
            continue
        cost = len(json.dumps({name: text}, ensure_ascii=False).encode())
        if len(kept) >= METADATA_KEYS or size + cost > METADATA_BYTES:
            break
        kept[name] = text
        size += cost
    return kept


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
    """A small CSV's columns and rows, read whole (a manifest, a table document)."""
    if len(data) > INSPECT_BYTES:
        raise ValueError("CSV exceeds the size read whole")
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


def _records(path: str, data: bytes) -> list[dict[str, Any]]:
    """A listing's records: a CSV's rows, or a JSON array of objects (alone, or the one
    array its top-level object holds)."""
    if suffix_of(path) == ".csv":
        return list(csv_rows(data)[1])
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise ValueError("Cannot read JSON") from error
    if isinstance(value, dict):
        arrays = [v for v in value.values() if isinstance(v, list)]
        value = arrays[0] if len(arrays) == 1 else []
    if not isinstance(value, list) or len(value) > 100_000:
        return []
    return [v for v in value if isinstance(v, dict)]


def _resolver(paths: set[str], listing_path: str) -> Callable[[Any], str | None]:
    """A value as one of the folder's files: as written, or relative to the listing."""
    beside = PurePosixPath(listing_path).parent

    def resolve(value: Any) -> str | None:
        if not isinstance(value, str) or not value.strip() or len(value) > 1000:
            return None
        text = value.strip()
        while text.startswith(("./", "/")):
            text = text[1:] if text.startswith("/") else text[2:]
        for candidate in (text, str(beside / text)):
            try:
                path = path_of(candidate)
            except ValueError:
                continue
            if path in paths and path != listing_path:
                return path
        return None

    return resolve


def manifest_entries(
    path: str, data: bytes, paths: set[str]
) -> tuple[str, dict[str, dict[str, str]], int] | None:
    """When the file lists the folder's own files: the column naming them, each listed
    file's metadata (its record's other columns, whatever they are called), and how many
    records named none.

    The column is one whose filled values are files of the folder, at least
    MANIFEST_SHARE of them and two (one, for a file of one record); of those, the one
    naming most, the first of those tied. None when no column is."""
    try:
        records = _records(path, data)
    except ValueError:
        return None
    if not records:
        return None
    resolve = _resolver(paths, path)
    columns = list(dict.fromkeys(k for record in records for k in record))
    best: tuple[int, str] | None = None
    for column in columns:
        filled = [r[column] for r in records if _text(r.get(column))]
        named = sum(resolve(v) is not None for v in filled)
        if (
            filled
            and named >= ceil(MANIFEST_SHARE * len(filled))
            and (named >= 2 or len(records) == 1)
            and (best is None or named > best[0])
        ):
            best = (named, column)
    if best is None:
        return None
    column = best[1]
    entries: dict[str, dict[str, str]] = {}
    unnamed = 0
    for record in records:
        target = resolve(record.get(column))
        if target is None:
            unnamed += 1
            continue
        kept = entries.setdefault(target, {})
        for key, value in bounded({k: v for k, v in record.items() if k != column}).items():
            kept.setdefault(key, value)
    return column, entries, unnamed


def _title(metadata: dict[str, str], path: str) -> str:
    """A document's title: the one its metadata gives, else its file name."""
    for key, value in metadata.items():
        if key.casefold() == "title":
            return value
    return PurePosixPath(path).stem


def inspect(files: list[Stored], read: Read) -> Bundle:
    """What each uploaded file is: a document (with its metadata), a table, a manifest,
    or skipped with why. `read` returns a file's bytes; it is called only for a file of
    at most INSPECT_BYTES whose contents decide what it is."""
    paths = {f.path for f in files}
    if len(paths) != len(files) or len(files) > MAX_FILES:
        raise ValueError("Bundle file count or identity is invalid")
    ordered = sorted(files, key=lambda f: f.path)
    skipped: list[dict[str, str]] = []
    warnings: list[str] = []
    declared: dict[str, dict[str, str]] = {}
    manifests: list[str] = []
    for f in ordered:
        if suffix_of(f.path) not in {".csv", *LISTING_TYPES} or f.size > INSPECT_BYTES:
            continue
        found = manifest_entries(f.path, read(f.path), paths)
        if found is None:
            continue
        column, entries, unnamed = found
        manifests.append(f.path)
        if unnamed:
            warnings.append(
                f"{f.path}: {unnamed} record(s) name no file of this folder in '{column}'."
            )
        for target, said in entries.items():
            kept = declared.setdefault(target, {})
            for key, value in said.items():
                if kept.setdefault(key, value) != value:
                    warnings.append(
                        f"{f.path}: '{key}' of {target} differs from an earlier listing; "
                        "the earlier value is kept."
                    )
    units: list[Unit] = []
    tables: list[str] = []
    for f in ordered:
        suffix = suffix_of(f.path)
        if f.path in manifests:
            skipped.append({"path": f.path, "reason": "manifest"})
            if suffix == ".csv":
                tables.append(f.path)
            continue
        media = TEXT_TYPES.get(suffix)
        if media is None:
            skipped.append({"path": f.path, "reason": "unsupported"})
            continue
        own: dict[str, Any] = {}
        document_type = "document"
        referenced = False
        title = ""
        if suffix == ".csv":
            tables.append(f.path)
            document_type = "table"
            if f.size > TABLE_DOCUMENT_BYTES:
                skipped.append({"path": f.path, "reason": "table_only"})
                continue
        elif suffix in {".md", ".txt", ".html", ".htm"} and f.size <= INSPECT_BYTES:
            body = read(f.path)
            if not body.strip():
                skipped.append({"path": f.path, "reason": "empty_document"})
                continue
            if suffix == ".md":
                try:
                    own = frontmatter(body)[0]
                except ValueError:
                    warnings.append(f"{f.path}: its front matter could not be read.")
            referenced = suffix != ".txt" and bool(_IMAGE_REFERENCE.search(body))
        elif suffix in {".yaml", ".yml"}:
            if f.size > INSPECT_BYTES:
                skipped.append({"path": f.path, "reason": "configuration"})
                continue
            try:
                spec = yaml_object(read(f.path).decode("utf-8-sig"))
            except ValueError, UnicodeDecodeError:
                skipped.append({"path": f.path, "reason": "unreadable_yaml"})
                continue
            if not (spec.get("openapi") or spec.get("swagger")):
                skipped.append({"path": f.path, "reason": "configuration"})
                continue
            info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
            document_type = "api_spec"
            title = _text(info.get("title"))
            own = {"api_version": info.get("version")}
        metadata = bounded({**own, **declared.get(f.path, {})})
        units.append(
            Unit(
                path=f.path,
                media_type=media,
                file_sha256=f.sha256,
                size=f.size,
                title=title or _title(metadata, f.path),
                document_type=document_type,
                metadata=metadata,
                referenced_media=referenced,
            )
        )
    if any(u.referenced_media for u in units):
        warnings.append(
            "Referenced images are not fetched automatically; missing assets remain unverified."
        )
    if not units:
        raise ValueError("No analyzable documents in this bundle")
    return Bundle(units, skipped, warnings, tables, manifests)
