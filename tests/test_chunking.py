from app.tools.chunking import chunk_sections, split_text
from app.tools.filings import Section


def words(text: str) -> int:
    return len(text.split())


def lines(n: int) -> str:
    return "\n".join(f"line {i} has exactly six words" for i in range(n))


def test_chunks_stay_within_the_limit_and_overlap():
    chunks = split_text(lines(20), words, max_tokens=24, overlap=6)
    assert all(words(c) <= 24 for c in chunks)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.splitlines()[0] == previous.splitlines()[-1]
    seen = {line for c in chunks for line in c.splitlines()}
    assert seen == set(lines(20).splitlines())  # nothing is lost


def test_long_lines_are_split_by_sentence_then_words():
    sentences = "Alpha beta gamma delta. Epsilon zeta eta theta."
    assert split_text(sentences, words, max_tokens=4, overlap=0) == [
        "Alpha beta gamma delta.",
        "Epsilon zeta eta theta.",
    ]
    run_on = " ".join(["word"] * 50)
    chunks = split_text(run_on, words, max_tokens=8, overlap=0)
    assert all(words(c) <= 8 for c in chunks)
    assert sum(words(c) for c in chunks) == 50


def test_unbroken_text_and_number_only_chunks():
    assert split_text("x" * 100, len, max_tokens=30, overlap=0) == ["x" * 25] * 4
    assert split_text("12\n34\n- 5 -", words) == []
    assert split_text("", words) == []


def test_whole_document_fallback_skips_extracted_sections():
    risk = "Item 1A. Risk Factors\nSuppliers may fail."
    sections = [
        Section(name="risk_factors", title="Item 1A", text=risk),
        Section(name="full_document", title="10-K", text=f"Cover page.\n{risk}\nAnalysis here."),
    ]
    chunks = chunk_sections(sections, words)
    assert [(c.section, c.index, c.text) for c in chunks] == [
        ("risk_factors", 0, risk),
        ("full_document", 0, "Cover page."),
        ("full_document", 1, "Analysis here."),
    ]
