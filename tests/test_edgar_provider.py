import datetime as dt
import json

import pytest

from app.tools import filing_sections
from app.tools.edgar import TICKERS_URL
from app.tools.filings import FilingsError, FilingsNotFound, UnsupportedFiler
from tests.edgar_fakes import FakeSec, edgar_provider
from tests.edgar_fixtures import ANNUAL, fixture_json


def submissions(*rows) -> bytes:
    """rows of (form, filing_date, report_date)"""
    recent = {
        "form": [r[0] for r in rows],
        "filingDate": [r[1] for r in rows],
        "reportDate": [r[2] for r in rows],
        "accessionNumber": [f"0000320193-26-{i:06d}" for i in range(len(rows))],
        "primaryDocument": [f"doc-{r[2].replace('-', '')}.htm" for r in rows],
    }
    return json.dumps({"name": "Test Co", "filings": {"recent": recent}}).encode()


async def test_bundle_from_recorded_responses(tmp_path):
    sec = FakeSec()
    bundle = await edgar_provider(tmp_path, sec).get_filings("aapl")
    assert (bundle.ticker, bundle.cik, bundle.company_name) == ("AAPL", 320193, "Apple Inc.")
    # The June 10-Q is superseded by the September 10-K.
    [annual] = bundle.filings
    assert (annual.form, annual.accession) == ("10-K", ANNUAL)
    assert annual.report_date == dt.date(2026, 9, 26)
    assert annual.url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm"
    )
    assert [s.name for s in annual.sections] == ["business", "risk_factors", "mdna"]
    assert bundle.facts.metrics["revenue"].annual[-1].value == 478_834_000_000
    assert bundle.warnings == []
    assert len(sec.requests) == 4  # tickers, submissions, 10-K, company facts


async def test_second_run_makes_no_requests(tmp_path):
    await edgar_provider(tmp_path).get_filings("AAPL")
    sec = FakeSec()
    provider = edgar_provider(tmp_path, sec)  # a new process would start like this
    await provider.get_filings("AAPL")
    assert sec.requests == []
    assert provider.request_count == 0


async def test_expired_metadata_is_refetched_but_filings_are_not(tmp_path):
    await edgar_provider(tmp_path).get_filings("AAPL")
    sec = FakeSec()
    await edgar_provider(tmp_path, sec, metadata_ttl_s=-1).get_filings("AAPL")
    assert len(sec.requests) == 3
    assert not any("/Archives/" in url for url in sec.urls)


async def test_document_text_comes_from_the_cache(tmp_path):
    sec = FakeSec()
    provider = edgar_provider(tmp_path, sec)
    await provider.get_filings("AAPL")
    before = len(sec.requests)
    document = await provider.get_document(ANNUAL)
    assert document.form == "10-K"
    assert "Business paragraph 29" in document.sections[0].text
    assert len(sec.requests) == before
    with pytest.raises(FilingsNotFound):
        await provider.get_document("0000000000-00-000000")


async def test_new_parser_version_reparses_without_downloading(tmp_path, monkeypatch):
    await edgar_provider(tmp_path).get_filings("AAPL")
    newer = filing_sections.PARSER_VERSION + 1
    monkeypatch.setattr("app.tools.edgar.PARSER_VERSION", newer)
    sec = FakeSec()
    provider = edgar_provider(tmp_path, sec)
    await provider.get_filings("AAPL")
    assert sec.requests == []
    assert provider._cache.get_filing(ANNUAL).parser_version == newer


async def test_later_10q_is_included(tmp_path):
    body = submissions(
        ("10-Q", "2026-10-30", "2026-09-30"),
        ("10-K", "2026-02-20", "2025-12-31"),
        ("10-Q", "2025-10-30", "2025-09-30"),
    )
    bundle = await edgar_provider(tmp_path, FakeSec({"submissions": body})).get_filings("AAPL")
    assert [(f.form, f.report_date.isoformat()) for f in bundle.filings] == [
        ("10-K", "2025-12-31"),
        ("10-Q", "2026-09-30"),
    ]


async def test_recent_listing_without_10k_and_old_10k_are_warned(tmp_path):
    new = submissions(("10-Q", "2026-10-30", "2026-09-30"))
    bundle = await edgar_provider(tmp_path / "a", FakeSec({"submissions": new})).get_filings("AAPL")
    assert any("no 10-K" in w for w in bundle.warnings)

    old = submissions(("10-K", "2025-02-01", "2024-12-31"))
    bundle = await edgar_provider(tmp_path / "b", FakeSec({"submissions": old})).get_filings("AAPL")
    assert any("old" in w for w in bundle.warnings)


@pytest.mark.parametrize(
    "rows",
    [
        [("20-F", "2026-04-01", "2025-12-31")],
        [("40-F", "2026-04-01", "2025-12-31"), ("10-K", "2022-02-01", "2021-12-31")],
        [("8-K", "2026-04-01", "2026-04-01")],
    ],
)
async def test_unsupported_filers(tmp_path, rows):
    sec = FakeSec({"submissions": submissions(*rows)})
    with pytest.raises(UnsupportedFiler):
        await edgar_provider(tmp_path, sec).get_filings("AAPL")
    assert not any("/Archives/" in url for url in sec.urls)


async def test_unknown_ticker_and_dotted_share_class(tmp_path):
    with pytest.raises(FilingsNotFound, match="ZZZZ"):
        await edgar_provider(tmp_path).get_filings("ZZZZ")
    cik = next(
        r["cik_str"]
        for r in fixture_json("company_tickers.json").values()
        if r["ticker"] == "BRK-B"
    )
    sec = FakeSec()
    with pytest.raises(FilingsError):  # no fixture beyond the lookup
        await edgar_provider(tmp_path, sec).get_filings("BRK.B")
    assert f"{cik:010d}" in sec.urls[-1]


async def test_sec_404_is_an_outage_not_an_unknown_ticker(tmp_path):
    with pytest.raises(FilingsError) as e:
        await edgar_provider(tmp_path, FakeSec({"submissions": 404})).get_filings("AAPL")
    assert not isinstance(e.value, FilingsNotFound)


async def test_one_failed_document_leaves_the_other(tmp_path):
    body = submissions(("10-Q", "2026-10-30", "2026-09-30"), ("10-K", "2026-02-20", "2025-12-31"))
    sec = FakeSec({"submissions": body, "doc-20260930": 404})
    bundle = await edgar_provider(tmp_path, sec).get_filings("AAPL")
    assert [f.form for f in bundle.filings] == ["10-K"]
    assert any("10-Q" in w and "unavailable" in w for w in bundle.warnings)


async def test_no_loadable_filing_is_an_error(tmp_path):
    with pytest.raises(FilingsError, match="no filing could be loaded"):
        await edgar_provider(tmp_path, FakeSec({"/Archives/": 404})).get_filings("AAPL")


async def test_missing_company_facts_degrades_to_a_warning(tmp_path):
    bundle = await edgar_provider(tmp_path, FakeSec({"companyfacts": 404})).get_filings("AAPL")
    assert bundle.facts is None
    assert any("company facts" in w for w in bundle.warnings)
    assert bundle.filings


async def test_broken_response_is_wrapped_and_not_cached(tmp_path):
    with pytest.raises(FilingsError) as raised:
        broken = FakeSec({TICKERS_URL: b"<html>maintenance</html>"})
        await edgar_provider(tmp_path, broken).get_filings("AAPL")
    assert str(raised.value) == "EDGAR failed for AAPL (JSONDecodeError)"
    assert (await edgar_provider(tmp_path).get_filings("AAPL")).filings


async def test_broken_company_facts_are_named_by_type_only(tmp_path, caplog):
    broken = FakeSec({"companyfacts": b'{"facts": "not an object"}'})

    bundle = await edgar_provider(tmp_path, broken).get_filings("AAPL")

    (warning,) = [w for w in bundle.warnings if "company facts" in w]
    assert warning == "XBRL company facts unavailable: AttributeError"  # not the library's text
    assert "has no attribute" in caplog.text  # which stays in the log


async def test_the_service_s_own_facts_error_is_kept(tmp_path):
    bundle = await edgar_provider(tmp_path, FakeSec({"companyfacts": 404})).get_filings("AAPL")

    assert any("unavailable: SEC returned HTTP 404 for https://" in w for w in bundle.warnings)
