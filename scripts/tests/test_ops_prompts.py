"""knoria_ops prompts-push: a folder of prompt files stored as one set under its content's
hash, once; the stored bytes are the set the id names (core/prompts.decoded reads them)."""

import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
from ops import prompts as ops_prompts

from core import prompts


class Bucket:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[dict] = []

    def head_object(self, Bucket: str, Key: str) -> dict:
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {}

    def put_object(self, **put) -> None:
        assert put["IfNoneMatch"] == "*"
        self.puts.append(put)
        self.objects[put["Key"]] = put["Body"]


def written(folder: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = folder / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return folder


def test_a_folder_is_stored_once_under_the_hash_of_what_it_holds(tmp_path):
    folder = written(tmp_path, {"query/review/system": "Check the answer.\n", "a": "b\n"})
    bucket = Bucket()
    found = ops_prompts.push(bucket, "artifacts", folder)
    assert found == prompts.set_id({"query/review/system": "Check the answer.", "a": "b"})
    [put] = bucket.puts
    assert put["Key"] == f"prompts/sets/{found}.json"
    assert prompts.decoded(found, put["Body"]) == {
        "query/review/system": "Check the answer.",
        "a": "b",
    }
    # The same files again: nothing is written over a stored set.
    assert ops_prompts.push(bucket, "artifacts", folder) == found
    assert len(bucket.puts) == 1


def test_a_changed_prompt_is_another_set(tmp_path):
    bucket = Bucket()
    first = ops_prompts.push(bucket, "artifacts", written(tmp_path / "1", {"a": "one\n"}))
    second = ops_prompts.push(bucket, "artifacts", written(tmp_path / "2", {"a": "two\n"}))
    assert first != second and len(bucket.objects) == 2


def test_an_empty_folder_is_not_a_set(tmp_path):
    with pytest.raises(SystemExit):
        ops_prompts.push(Bucket(), "artifacts", tmp_path)


def test_the_repositorys_prompts_are_pushed_by_default():
    bucket = Bucket()
    assert ops_prompts.push(bucket, "artifacts", None) == prompts.bundled_id()
