"""merge_within joins an entity to the first group, in order, that shares its concept and
a name: the same groups as scanning every group, found by an index."""

import random

from core.documents.extract import Validated
from core.documents.model import DocumentEntity, Evidence
from core.documents.resolve import _names, merge_within


def scanned(entities: list[DocumentEntity]) -> list[tuple[str, list[str]]]:
    """The groups as the plain scan makes them: (first id, every id joined), in order."""
    groups: list[tuple[str, str, set[str], list[str]]] = []
    for e in entities:
        same = next((g for g in groups if g[1] == e.concept and g[2] & _names(e)), None)
        if same is None:
            groups.append((e.id, e.concept, set(_names(e)), [e.id]))
        else:
            same[2].update(_names(e))
            same[3].append(e.id)
    return [(g[0], g[3]) for g in groups]


def test_the_index_makes_the_groups_the_scan_makes():
    pick = random.Random(7)
    words = ["운영팀", "라이브운영팀", "LiveOps", "QA팀", "강남점", "1호점", "본점"]
    for _ in range(300):
        entities = [
            DocumentEntity(
                id=f"e{i}",
                name=pick.choice(words),
                aliases=pick.sample(words, pick.randint(0, 2)),
                concept=pick.choice(["team", "store"]),
                mentions=[Evidence(segment=0, quote="x", start=0, end=1)],
            )
            for i in range(pick.randint(1, 12))
        ]
        parts = [
            Validated(
                summary="",
                entities=entities[:cut],
                relations=[],
                statements=[],
                class_proposals=[],
                relation_proposals=[],
                rejected=[],
            )
            for cut in [len(entities)]
        ]
        merged = merge_within(parts)
        expected = scanned(entities)
        assert [e.id for e in merged.entities] == [first for first, _ in expected]
        for entity, (_, joined) in zip(merged.entities, expected, strict=True):
            assert len(entity.mentions) == len(joined)
