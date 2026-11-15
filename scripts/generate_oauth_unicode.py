"""Rebuild pinned OAuth name data; downloads must match the reviewed source hashes."""

import argparse
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "packages/apps/mcp/src/knoria_mcp/unicode_data"


def records(text: str) -> Iterator[list[str]]:
    for line in text.splitlines():
        body = line.split("#", 1)[0].strip()
        if body:
            yield [part.strip() for part in body.split(";")]


def interval(value: str) -> tuple[int, int]:
    first, _, last = value.partition("..")
    return int(first, 16), int(last or first, 16)


def generate(sources: dict[str, str]) -> bytes:
    scripts = [[*interval(row[0]), row[1]] for row in records(sources["scripts"])]
    confusables = {
        "".join(chr(int(part, 16)) for part in row[0].split()): "".join(
            chr(int(part, 16)) for part in row[1].split()
        )
        for row in records(sources["confusables"])
    }
    ignorable = [
        list(interval(row[0]))
        for row in records(sources["derived"])
        if row[1] == "Default_Ignorable_Code_Point"
    ]
    return (
        json.dumps(
            {
                "scripts": sorted(scripts),
                "confusables": confusables,
                "ignorable": sorted(ignorable),
            },
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    manifest = json.loads((DATA / "manifest.json").read_text())
    sources = {}
    args.source_dir.mkdir(parents=True, exist_ok=True)
    for key, info in manifest["sources"].items():
        path = args.source_dir / info["filename"]
        if args.download and not path.exists():
            with urlopen(info["url"], timeout=30) as response:
                body = response.read(4 * 1024 * 1024 + 1)
            if len(body) > 4 * 1024 * 1024 or hashlib.sha256(body).hexdigest() != info["sha256"]:
                raise ValueError(f"Unreviewed Unicode source: {key}")
            path.write_bytes(body)
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != info["sha256"]:
            raise ValueError(f"Unicode source hash mismatch: {key}")
        sources[key] = body.decode("utf-8-sig")
    output = generate(sources)
    if hashlib.sha256(output).hexdigest() != manifest["output_sha256"]:
        raise ValueError("Generated data differs from the reviewed output hash.")
    if args.check:
        if (DATA / "security.json").read_bytes() != output:
            raise ValueError("Packaged Unicode data differs from its reproducible output.")
    else:
        (DATA / "security.json").write_bytes(output)
    print("Unicode source hashes, output hash and reproducibility verified.")


if __name__ == "__main__":
    main()
