"""Synthetic knowledge at a size (scripts/scale_clone.py): clones named apart, a query
over one read back onto its original, `foreign` clones about something else."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[3] / "packages/core/tests"))
from scale_clone import clone, original, unclone
from test_linking import KNOWLEDGE

TEXT = KNOWLEDGE.model_dump_json()
HANGUL = re.compile(r"[가-힣]+")


def words(snapshot, table_id):
    t = snapshot.table(table_id)
    return {w for c in t.columns for w in HANGUL.findall(c.label)} | set(HANGUL.findall(t.label))


def test_each_clone_is_named_apart_and_named_back_to_its_original():
    made = clone(TEXT, 3, "product", shuffled=True)

    assert len(made.tables) == 3 * len(KNOWLEDGE.tables)
    assert {original(t.id) for t in made.tables} == {t.id for t in KNOWLEDGE.tables}
    assert {j.child_table for j in made.joins} >= {"dw.sales__s1", "dw.sales__s2"}
    assert unclone('SELECT 1 FROM "dw"."sales__s2" s JOIN dw.users__s2 u') == (
        'SELECT 1 FROM "dw"."sales" s JOIN dw.users u'
    )


def test_a_foreign_clone_is_the_same_shape_in_other_words():
    made = clone(TEXT, 2, "foreign")
    first, second = made.table("dw.sales"), made.table("dw.sales__s1")

    assert [c.name for c in first.columns] == [c.name for c in second.columns]
    assert words(made, "dw.sales") and not words(made, "dw.sales") & words(made, "dw.sales__s1")
    # The original keeps its words.
    assert words(made, "dw.sales") == words(KNOWLEDGE, "dw.sales")
