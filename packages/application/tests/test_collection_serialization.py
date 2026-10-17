import json

from application.documents.collection_serialization import HEAD_BYTES, PART_BYTES, pack, unpack


def test_membership_root_stays_bounded_when_membership_outgrows_one_page_of_references():
    values = {"document_ids": [f"bundle-document-{i:028x}" for i in range(130_001)], "name": "자료"}
    head, pages = pack(values)
    assert len(head.encode()) < HEAD_BYTES
    assert len(pages) > 128
    assert all(len(page.encode()) <= PART_BYTES for page in pages.values())
    assert json.loads(unpack(head, pages.__getitem__)) == values
    assert pack(values) == (head, pages)


def test_legacy_inline_membership_and_unicode_pages_are_read_without_loss():
    legacy = '{"document_ids":["a","b"],"name":"자료"}'
    assert json.loads(
        unpack(legacy, lambda _: (_ for _ in ()).throw(AssertionError()))
    ) == json.loads(legacy)
    value = {"warnings": ["자료 설명" * 400 for _ in range(150)]}
    head, pages = pack(value)
    assert all(len(page.encode()) <= PART_BYTES for page in pages.values())
    assert json.loads(unpack(head, pages.__getitem__)) == value
