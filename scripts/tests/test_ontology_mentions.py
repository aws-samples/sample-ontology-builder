"""Mention evidence is multilingual, scoped and never an executable interpretation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from ontology_mentions import MentionIndex, expanded_tables, seed_tables

from core.knowledge.forms import basis
from core.knowledge.model import CodeDomain, TextForm
from core.tests.test_linking import KNOWLEDGE


def test_negative_and_overlapping_mentions_remain_candidates_not_decisions():
    matches = MentionIndex(KNOWLEDGE).find("모바일 매출 말고 매출을 봐줘")
    assert {"모바일 매출", "매출"} <= {match.text for match in matches}
    assert any(candidate.kind == "term" for match in matches for candidate in match.candidates)
    assert "dw.sales" in seed_tables(matches)
    # A connector must not decide inclusion/exclusion or author SQL/specs.
    assert not hasattr(matches[0], "selected")
    assert not hasattr(matches[0], "filter")


def test_current_japanese_forms_match_with_original_offsets():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    metric = snapshot.metrics[0]
    metric.i18n["ja"] = TextForm(
        label="売上",
        synonyms=["売上高"],
        origin="edited",
        basis=basis(metric.label, metric.description, metric.synonyms),
    )
    question = "東京の売上高を見せて"
    matches = MentionIndex(snapshot).find(question)
    found = [match for match in matches if any(c.id == metric.id for c in match.candidates)]
    assert {m.text for m in found} == {"売上", "売上高"}
    assert all(question[m.start : m.end] == m.text for m in found)
    metric.i18n["ja"].needs_review = True
    assert not MentionIndex(snapshot).find(question)


def test_homonymous_codes_keep_their_domain_and_parent_conditions():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    column = snapshot.tables[0].columns[-1]
    snapshot.tables[2].columns[0].code_domain = "C2"
    snapshot.code_domains.append(
        CodeDomain(
            id="C2",
            table="meta.codes",
            code_column="cd",
            label_column=None,
            conditions=[("kind", "other")],
            values={"1": "한국"},
        )
    )
    assert column.code_domain == "C1"
    matches = MentionIndex(snapshot).find("한국")
    found = [c for m in matches for c in m.candidates if c.kind == "code"]
    assert {(c.domain, c.value, c.conditions) for c in found} == {
        ("C1", "KR", ()),
        ("C2", "1", (("kind", "other"),)),
    }


def test_latin_word_boundaries_and_width_normalization():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    snapshot.metrics[0].synonyms = ["US", "new users"]
    index = MentionIndex(snapshot)
    assert not index.find("business")
    assert not index.find("\uff22\uff35\uff33\uff29\uff2e\uff25\uff33\uff33")
    assert not index.find("\uff38\uff35\uff33\uff39")
    matches = index.find("ＵＳ에서 new   users")
    assert {"\uff35\uff33", "new   users"} <= {m.text for m in matches}


def test_restricted_snapshot_never_adds_an_invisible_table():
    snapshot = KNOWLEDGE.model_copy(
        update={"tables": [KNOWLEDGE.tables[0]], "metrics": [], "terms": []}
    )
    matches = MentionIndex(snapshot).find("한국 매출 유저")
    assert seed_tables(matches) <= {"dw.sales"}
    assert expanded_tables(snapshot, matches, "한국 매출 유저") <= {"dw.sales"}
