from core.source_context.model import Citation, TermChoice


def test_reader_only_release_keeps_legacy_terms_in_the_legacy_format():
    term = TermChoice(term="customer", meaning="An account")
    legacy = term.model_dump()
    assert "citations" not in legacy
    assert TermChoice.model_validate(legacy).citations == []


def test_reader_keeps_all_citations_and_the_representative_when_writing_again():
    first = Citation(document_id="a", segment=0, quote="An account", start=0, end=10)
    second = first.model_copy(update={"document_id": "b"})
    term = TermChoice(
        term="customer", meaning="An account", citation=first, citations=[first, second]
    )
    read = TermChoice.model_validate_json(term.model_dump_json())
    assert read.citations == [first, second]
    assert read.citation == first
