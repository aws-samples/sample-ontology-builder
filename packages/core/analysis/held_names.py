"""Whether a column that holds another table's keys is named for one of that table's things: a
short question of its own, asked before the table is interpreted (interpret.interpret_table).

That the values are alike says nothing of what the column is: lists are lettered and numbered
alike. Its name does. But who interprets a table and is shown the other one writes the column as
that table's whatever its name says: of three made-up companies' columns for a house, a phase and
a mode, all lettered as another list is, six of nine readings called them a group, a pool and a
machine though told never to bend a name (2026-12-29). So the name is asked about by itself: the
words it is short for first, what the other table lists next, and only then whether they are the
same thing. Asked READINGS times, and the same said each time, the column is given to the
interpreter as one that names those things (keys_held); any other is interpreted as though the
other table had never been shown, for a person to confirm (knowledge.unconfirmed_pairs).

A column measured to name other rows of its own table (own_rows) is asked about in the same way,
with what was measured and how to weigh it: there the rows do speak, and it is refused only where
its name can say no such thing.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from core.analysis.keys_held import VALUE_LENGTH, HeldKeys
from core.analysis.own_rows import as_told
from core.analysis.profile import ColumnProfile, TableProfile
from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.prompts import text
from core.sources.catalog import Column, Table
from core.untrusted import BLOCK

RUNS_AS = {"named_things": ("api", "worker")}
log = logging.getLogger(__name__)

TOOL = "record_names"
READINGS = 2
# The columns of the table shown beside those asked about, and the values of each.
COLUMNS_SHOWN = 60
VALUES_SHOWN = 4
VALUES_ASKED = 10


class NamedThings(BaseModel):
    """The columns named for the things of a table whose keys they hold, and what reading them
    took."""

    held: list[HeldKeys] = []
    tokens: dict[str, int] = {}


def _asked(held: Sequence[HeldKeys]) -> dict[str, list[HeldKeys]]:
    """What each column is asked about, by its name: the tables whose keys it holds."""
    asked: dict[str, list[HeldKeys]] = {}
    for one in held:
        asked.setdefault(one.column, []).append(one)
    return asked


def request(
    table: Table, profile: TableProfile, held: Sequence[HeldKeys], model_id: str
) -> dict[str, Any]:
    """The model request reading what the columns `held` are named for."""
    profiles = {c.name: c for c in profile.columns}
    columns = {c.name: c for c in [*table.columns, *table.partition_keys]}
    payload = {
        "table": _said(table.name, table.description),
        "columns": [
            _shown(c, profiles.get(c.name), VALUES_SHOWN)
            for c in [*columns.values()][:COLUMNS_SHOWN]
        ],
        "asked": [
            {
                "id": f"C{i}",
                "column": _shown(columns[name], profiles.get(name), VALUES_ASKED)
                if name in columns
                else {"name": name},
                "different_values": of[0].values,
                "tables": [
                    {"id": f"T{n}", "table": one.table.rsplit(".", 1)[-1]}
                    | (
                        {"itself": as_told(one)}
                        if one.alike
                        else {
                            "key": one.key,
                            "keys_there_are": one.keys,
                            "rows_found": one.found,
                            "shown": one.shown,
                        }
                    )
                    for n, one in enumerate(of)
                ],
            }
            for i, (name, of) in enumerate(_asked(held).items())
        ],
    }
    own = [{"text": text("analysis/held-names/own-rows")}] if any(h.alike for h in held) else []
    words = {"type": "string"}
    read = {
        "type": "object",
        "properties": {
            "id": words | {"description": "The column's id"},
            "name_is": words
            | {"description": "The word or words its name is, or is short for, written out"},
            "lists": words | {"description": "What one row of the other table is"},
            "table": words
            | {"description": 'The id of the table whose things it is named for, or ""'},
        },
        "required": ["id", "name_is", "lists", "table"],
    }
    return dict(
        modelId=model_id,
        system=[{"text": text("analysis/held-names/system")}, *own, BLOCK],
        messages=[
            {
                "role": "user",
                "content": [{"text": json.dumps(payload, ensure_ascii=False)}],
            }
        ],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "What each column is named for.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {"names": {"type": "array", "items": read}},
                                "required": ["names"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )


def _said(name: str, comment: str | None) -> dict[str, str]:
    """A name, with what its source says of it."""
    return {"name": name} | ({"comment": comment} if comment and comment.strip() else {})


def _shown(column: Column, profile: ColumnProfile | None, most: int) -> dict[str, Any]:
    values = [v.value for v in profile.values if len(v.value) <= VALUE_LENGTH] if profile else []
    return _said(column.name, column.description) | {"type": column.type, "values": values[:most]}


def named_in(response: Mapping[str, Any], held: Sequence[HeldKeys]) -> dict[str, str]:
    """The table each column was read to be named for the things of; one of none, one that is
    not asked about, and one answered two ways are not in it."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(uses) != 1 or uses[0].get("name") != TOOL:
        return {}
    body = uses[0].get("input")
    items = body.get("names") if isinstance(body, dict) else None
    places = {f"C{i}": (name, of) for i, (name, of) in enumerate(_asked(held).items())}
    read: dict[str, set[str]] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or (at := places.get(str(item.get("id")))) is None:
            continue
        name, of = at
        ids = {f"T{n}": one.table for n, one in enumerate(of)}
        read.setdefault(name, set()).add(ids.get(str(item.get("table")), ""))
    return {name: said.pop() for name, said in read.items() if len(said) == 1 and said != {""}}


def named_things(
    table: Table, profile: TableProfile, held: Sequence[HeldKeys], client: Any, model_id: str
) -> NamedThings:
    """Those of `held` whose column is named for the things of its table, read READINGS times
    and the same each time. None to read: nothing is asked. Not read: none is."""
    if not held:
        return NamedThings()
    reads, spent = [], dict[str, int]()
    for _ in range(READINGS):
        try:
            response = client.converse(**request(table, profile, held, model_id))
        except Exception:  # not read: the table is interpreted as though none were held
            log.warning("held_names.failed table=%s", table.name, exc_info=True)
            break
        for kind, count in tokens_of(response.get("usage", {})).items():
            spent[kind] = spent.get(kind, 0) + count
        reads.append(named_in(response, held))
        if not reads[-1]:
            break  # nothing the two could say the same of
    alike = len(reads) == READINGS
    named = [h for h in held if alike and all(read.get(h.column) == h.table for read in reads)]
    log.info("held_names.read columns=%d named=%d", len(_asked(held)), len(named))
    return NamedThings(held=named, tokens=spent)
