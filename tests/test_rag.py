import datetime as dt

import pytest

from app.tools.filings import FilingDocument, Section
from app.tools.rag import ChromaRetriever
from app.tools.retrieval import Query, RetrievalError
from tests.edgar_fakes import edgar_provider
from tests.edgar_fixtures import ANNUAL
from tests.rag_fakes import WordHashEmbedder

SUPPLY = "Our suppliers in Asia may fail to deliver components."
MARGIN = "Gross margin increased because services revenue grew."


def document(accession="a-10k", form="10-K", report="2025-12-31", risk=SUPPLY, mdna=MARGIN):
    return FilingDocument(
        accession=accession,
        form=form,
        filing_date=dt.date.fromisoformat(report) + dt.timedelta(days=40),
        report_date=report,
        url=f"https://www.sec.gov/{accession}.htm",
        sections=[
            Section(name="risk_factors", title="Item 1A. Risk Factors", text=risk),
            Section(name="mdna", title="Item 7. MD&A", text=mdna),
        ],
    )


def ask(*questions, section=None):
    return [Query(text=q, section=section) for q in questions]


def retriever(path, embedder=None):
    return ChromaRetriever(path / "chroma", embedder or WordHashEmbedder())


async def test_passages_carry_source_metadata(tmp_path):
    r = retriever(tmp_path)
    assert await r.index("aapl", document()) == 2
    [passage] = await r.search("AAPL", ["a-10k"], ask("Which suppliers may fail?"), k=1)
    assert passage.text == SUPPLY
    assert (passage.ticker, passage.accession, passage.form) == ("AAPL", "a-10k", "10-K")
    assert passage.report_date == dt.date(2025, 12, 31)
    assert (passage.section, passage.section_title) == ("risk_factors", "Item 1A. Risk Factors")
    assert passage.url == "https://www.sec.gov/a-10k.htm"
    assert passage.questions == ["Which suppliers may fail?"]
    assert 0 < passage.score <= 1
    assert passage.id.startswith("AAPL:a-10k:risk_factors:00000:")


async def test_extracted_business_section_is_indexed_and_retrievable(tmp_path):
    provider = edgar_provider(tmp_path)
    await provider.get_filings("AAPL")
    r = retriever(tmp_path)
    await r.index("AAPL", await provider.get_document(ANNUAL))
    found = await r.search("AAPL", [ANNUAL], ask("business paragraph"), k=1)
    assert [(p.section, p.section_title) for p in found] == [("business", "Item 1. Business")]


async def test_second_run_embeds_nothing_and_keeps_ids(tmp_path):
    await retriever(tmp_path).index("AAPL", document())
    embedder = WordHashEmbedder()
    again = retriever(tmp_path, embedder)  # a new process would start like this
    assert await again.index("AAPL", document()) == 0
    assert embedder.passages_embedded == 0
    first = await again.search("AAPL", ["a-10k"], ask("suppliers"), k=2)
    assert first == await retriever(tmp_path).search("AAPL", ["a-10k"], ask("suppliers"), k=2)


async def test_changed_text_replaces_the_old_passage(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document())
    assert await r.index("AAPL", document(risk="Tariffs may raise our costs.")) == 1
    texts = {p.text for p in await r.search("AAPL", ["a-10k"], ask("suppliers tariffs"), k=10)}
    assert texts == {"Tariffs may raise our costs.", MARGIN}


async def test_search_is_limited_to_the_ticker_and_filings(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document())
    await r.index("AAPL", document("a-old", risk="An old supplier risk.", mdna="Old margin."))
    await r.index("MSFT", document("m-10k", risk="Cloud suppliers risk.", mdna="Cloud margin."))
    found = await r.search("AAPL", ["a-10k", "m-10k"], ask("suppliers margin"), k=10)
    assert {p.accession for p in found} == {"a-10k"}
    assert await r.search("AAPL", [], ask("suppliers"), k=3) == []


async def test_share_classes_sharing_a_filing_are_both_searchable(tmp_path):
    r = retriever(tmp_path)
    await r.index("GOOGL", document())
    await r.index("GOOG", document())
    assert await r.search("GOOG", ["a-10k"], ask("suppliers"), k=1)
    assert await r.search("GOOGL", ["a-10k"], ask("suppliers"), k=1)


async def test_repeated_text_appears_once_from_the_newer_filing(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document())
    await r.index("AAPL", document("a-10q", "10-Q", "2026-03-31", mdna="Quarterly margin fell."))
    found = await r.search("AAPL", ["a-10k", "a-10q"], ask("suppliers fail", "margin"), k=3)
    texts = [p.text for p in found]
    assert len(texts) == len(set(texts)) == 3
    assert next(p for p in found if p.text == SUPPLY).accession == "a-10q"
    assert next(p for p in found if p.text == SUPPLY).questions == ["suppliers fail", "margin"]


async def test_lightly_edited_repeat_keeps_the_newer_wording(tmp_path):
    old = (
        "A material part of our business involves cloud services, and we and our competitors "
        "continue to devote significant resources to developing them for many kinds of devices "
        "in markets where pricing and adoption remain uncertain."
    )
    new = old.replace("uncertain.", "unpredictable.")
    r = retriever(tmp_path)
    await r.index("AAPL", document(risk=old))
    await r.index("AAPL", document("a-10q", "10-Q", "2026-03-31", risk=new, mdna="Margin fell."))
    # Worded to match the older passage best.
    found = await r.search("AAPL", ["a-10k", "a-10q"], ask("cloud pricing remain uncertain"), k=3)
    [repeated] = [p for p in found if p.section == "risk_factors"]
    assert (repeated.accession, repeated.text) == ("a-10q", new)
    assert len(found) == 3  # the freed slot goes to another passage


async def test_same_wording_with_different_figures_is_kept_for_both_periods(tmp_path):
    wording = (
        "Management believes operating margin provides investors with useful information "
        "related to the profitability of our business after considering all of the selling, "
        "general and administrative expenses and other operating charges incurred. "
    )
    r = retriever(tmp_path)
    await r.index("AAPL", document(mdna=wording + "It was 28.7 in 2025 and 21.2 in 2024."))
    await r.index(
        "AAPL",
        document("a-10q", "10-Q", "2026-03-31", mdna=wording + "It was 34.4 in 2026 and 33.0."),
    )
    found = await r.search("AAPL", ["a-10k", "a-10q"], ask("operating margin profitability"), k=5)
    assert sorted(p.accession for p in found if p.section == "mdna") == ["a-10k", "a-10q"]


async def test_works_in_a_path_with_spaces_and_dash(tmp_path):
    r = retriever(tmp_path / "n8n automations" / "FinScout \u2014 data")
    await r.index("AAPL", document())
    assert await r.search("AAPL", ["a-10k"], ask("margin"), k=1)


async def test_embedding_failures_are_wrapped_without_their_details(tmp_path, caplog):
    class Broken(WordHashEmbedder):
        def embed_passages(self, texts):
            raise OSError(r"model download failed: C:\Users\someone\.cache")

    with pytest.raises(RetrievalError) as raised:
        await retriever(tmp_path, Broken()).index("AAPL", document())

    assert str(raised.value) == "retrieval failed (OSError)"
    assert "model download failed: C:" in caplog.text  # the details stay in the log


async def test_target_section_is_not_crowded_out_by_a_better_match_elsewhere(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document())
    # Worded like the risk passage, but asked of MD&A.
    question = "suppliers may fail to deliver components"
    [anywhere] = await r.search("AAPL", ["a-10k"], ask(question), k=1)
    [targeted] = await r.search("AAPL", ["a-10k"], ask(question, section="mdna"), k=1)
    assert (anywhere.section, targeted.section) == ("risk_factors", "mdna")


async def test_whole_document_text_answers_a_targeted_question(tmp_path):
    unlabelled = document().model_copy(
        update={
            "sections": [
                Section(name="risk_factors", title="Item 1A. Risk Factors", text=SUPPLY),
                Section(name="full_document", title="10-K (whole document)", text=MARGIN),
            ]
        }
    )
    r = retriever(tmp_path)
    await r.index("INTC", unlabelled)
    found = await r.search("INTC", ["a-10k"], ask("suppliers fail", section="mdna"), k=3)
    assert [p.text for p in found] == [MARGIN]


async def test_target_section_absent_from_the_filings_searches_everything(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document())
    found = await r.search("AAPL", ["a-10k"], ask("suppliers", section="business"), k=3)
    assert {p.text for p in found} == {SUPPLY, MARGIN}


async def test_each_filing_gets_a_share_of_the_results(tmp_path):
    r = retriever(tmp_path)
    await r.index("AAPL", document(mdna="Gross margin increased on services revenue."))
    await r.index("AAPL", document("a-10q", "10-Q", "2026-03-31", mdna="Costs rose this quarter."))
    question = "gross margin services revenue"
    [together] = await r.search("AAPL", ["a-10k", "a-10q"], ask(question, section="mdna"), k=1)
    apart = Query(text=question, section="mdna", each_filing=True)
    found = await r.search("AAPL", ["a-10k", "a-10q"], [apart], k=2)
    assert together.accession == "a-10k"
    assert [p.accession for p in found] == ["a-10k", "a-10q"]
