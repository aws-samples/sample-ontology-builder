"""knoria_ops apply-edits: a person's edits decided outside the web, read from a file as
the API's change set takes them; a term added is stamped as the API stamps one."""

import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter

from knoria_core.knowledge.edit import Change, TermAdd

sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
from knoria_ops import stamped_edits

NOW = datetime(2026, 10, 5, 3, 0, tzinfo=UTC)
TERM = {"term": "기본", "meaning": "m", "refers": [{"table": "dw.a"}], "default_scope": True}


def test_a_term_added_is_stamped_with_who_and_when_unless_the_file_says():
    [edit] = TypeAdapter(list[Change]).validate_python(
        stamped_edits({"edit": {"kind": "term.add", "term": TERM}}, "ruling", "d5", NOW)
    )
    assert isinstance(edit, TermAdd)
    assert (edit.term.source, edit.term.added_by, edit.term.added_at) == ("ops:ruling", "d5", NOW)
    said = {**TERM, "source": "user", "added_by": "u", "added_at": NOW.isoformat()}
    [kept] = stamped_edits({"changes": [{"kind": "term.add", "term": said}]}, "t", "ops", NOW)
    assert kept["term"]["added_by"] == "u"


def test_other_edits_are_taken_as_written():
    edit = {"kind": "term.remove", "term": "기본"}
    assert stamped_edits({"changes": [edit]}, "t", "ops", NOW) == [edit]
