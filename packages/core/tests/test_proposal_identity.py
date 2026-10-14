from datetime import UTC, datetime

import pytest

from core.documents.collection_knowledge import normalize_groups, proposal_groups
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.proposal_identity import prose


@pytest.mark.parametrize(
    "text",
    [
        "코드 'A  B'",
        '코드 "a  b"',
        "키 `a  b`",
        "키 ``a  b``",
        "a:\n  b: 1",
        "select  a FROM b",
        'JSON {"a":  "b"}',
        "코드 “A  B”",
        "코드 b'A  B'",
        "코드 r'A  B'",
        "코드 「A  B」",
    ],
)
def test_literal_code_and_structured_whitespace_stays_exact(text):
    assert prose(text) == text


def test_plain_spacing_is_normalized_without_erasing_case_numbers_or_negation():
    assert prose("  최근 7일  로그인  ") == "최근 7일 로그인"
    assert prose("사용자 'A  B'  조회") == "사용자 'A  B' 조회"
    assert prose("Customer's  profile") == "Customer's  profile"
    assert prose("코드 001") != prose("코드 1")
    assert prose("미결제 고객") != prose("결제 고객")


@pytest.mark.parametrize(
    "template",
    [
        "Customer's code is '{}', unlike supplier's code",
        "Don't use '{}' if it isn't supported",
        "Customers' code is '{}', unlike suppliers' code",
        "'Customer's code' uses '{}', unlike 'supplier's code'",
        "Code '{}' isn't the supplier's code",
    ],
)
def test_apostrophes_mixed_with_literals_preserve_the_whole_ambiguous_sentence(template):
    wide, narrow = template.format("A  B"), template.format("A B")
    assert prose(wide) == wide
    assert prose(narrow) == narrow
    assert prose(wide) != prose(narrow)


def test_analyses_with_possessives_keep_distinct_literal_alternatives():
    now = datetime.now(UTC)
    entries = []
    for id, code in (("wide", "A  B"), ("narrow", "A B")):
        text = f"Customer's code is '{code}', unlike supplier's code"
        entries.append(
            (
                Document(
                    id=id,
                    project_id="p",
                    name=f"{id}.md",
                    media_type="text/markdown",
                    uploaded_by="u",
                    uploaded_at=now,
                ),
                DocumentAnalysis(
                    project_id="p",
                    document_id=id,
                    version=1,
                    created_at=now,
                    model="fake",
                    prompt_version="fake",
                    statements=[
                        DocumentStatement(
                            id="s",
                            kind="definition",
                            term="Code",
                            text=text,
                            evidence=Evidence(segment=0, quote=text, start=0, end=len(text)),
                        ),
                    ],
                ),
            )
        )
    [group] = proposal_groups(entries)
    assert group["conflict"] and len(group["alternatives"]) == 2
    for option in group["alternatives"]:
        assert len(option["sources"]) == len(option["evidence"]) == 1


def test_case_and_prose_variants_keep_their_sources_and_original_families():
    now = datetime.now(UTC)
    entries = []
    for id, word, text, sha in [
        ("a", "Profile", "7일 로그인", "a" * 64),
        ("b", "profile", "7일  로그인", "a" * 64),
        ("c", "PROFILE", "7일 로그인", ""),
    ]:
        entries.append(
            (
                Document(
                    id=id,
                    project_id="p",
                    name=f"{id}.md",
                    media_type="text/markdown",
                    uploaded_by="u",
                    uploaded_at=now,
                    sha256=sha,
                ),
                DocumentAnalysis(
                    project_id="p",
                    document_id=id,
                    version=1,
                    created_at=now,
                    model="fake",
                    prompt_version="fake",
                    statements=[
                        DocumentStatement(
                            id="s",
                            kind="definition",
                            term=word,
                            text=text,
                            evidence=Evidence(segment=0, quote=text, start=0, end=len(text)),
                        )
                    ],
                ),
            )
        )
    [group] = proposal_groups(entries)
    assert not group["conflict"]
    [option] = group["alternatives"]
    assert len(option["variants"]) == 3 and len(option["evidence"]) == 3
    assert option["original_families"] == 1 and option["unclassified_sources"] == 1
    assert group["spellings"] == ["Profile", "profile", "PROFILE"]
    [again] = normalize_groups([group])
    assert again["id"] == group["id"] and len(again["alternatives"]) == 1


@pytest.mark.parametrize("template", ["값 '{}'", "값 “{}”", "값 b'{}'", "값 r'{}'"])
def test_different_literal_spaces_remain_alternatives(template):
    groups = [
        {
            "id": "old",
            "kind": "term",
            "name": "Code",
            "alternatives": [
                {
                    "id": str(i),
                    "value": {"term": "Code", "meaning": text},
                    "evidence": [],
                    "sources": [],
                }
                for i, text in enumerate([template.format("A  B"), template.format("A B")])
            ],
        }
    ]
    [group] = normalize_groups(groups)
    assert group["conflict"] and len(group["alternatives"]) == 2


def test_old_combined_literal_variants_are_flagged_instead_of_reassigning_their_sources():
    [group] = normalize_groups(
        [
            {
                "id": "old",
                "kind": "term",
                "name": "Code",
                "alternatives": [
                    {
                        "id": "old-option",
                        "value": {"term": "Code", "meaning": "값 “A  B”"},
                        "variants": [
                            {"term": "Code", "meaning": "값 “A  B”"},
                            {"term": "Code", "meaning": "값 “A B”"},
                        ],
                        "evidence": ["a", "b"],
                        "sources": [],
                    }
                ],
            }
        ]
    )
    assert group["alternatives"][0]["ambiguous_variants"]
