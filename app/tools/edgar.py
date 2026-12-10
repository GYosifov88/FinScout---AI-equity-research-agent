"""SEC EDGAR implementation of FilingsProvider."""

import asyncio
import datetime as dt
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.errors import public_reason
from app.storage.cache import CachedFiling, SourceCache
from app.tools.edgar_client import EdgarClient, RateLimiter
from app.tools.filing_sections import PARSER_VERSION, extract_sections, html_to_text
from app.tools.filings import (
    CompanyFacts,
    Filing,
    FilingDocument,
    FilingRef,
    FilingsBundle,
    FilingsError,
    FilingsNotFound,
    Section,
    SectionRef,
    UnsupportedFiler,
)
from app.tools.xbrl import parse_company_facts

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{document}"

FOREIGN_FORMS = {"20-F", "20-F/A", "40-F", "40-F/A"}
STALE_AFTER = dt.timedelta(days=460)  # a 10-K is due within a year plus filing time


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class EdgarProvider:
    def __init__(
        self,
        user_agent: str,
        cache: SourceCache,
        timeout_s: float = 180.0,
        metadata_ttl_s: float = 12 * 3600,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], dt.datetime] = _utc_now,
    ):
        self._client = EdgarClient(user_agent, limiter or RateLimiter(), transport, sleep)
        self._cache = cache
        self._timeout_s = timeout_s
        self._metadata_ttl_s = metadata_ttl_s
        self._now = now

    @property
    def request_count(self) -> int:
        """HTTP requests sent to SEC so far; cache hits do not count."""
        return self._client.request_count

    async def get_filings(self, ticker: str) -> FilingsBundle:
        try:
            return await asyncio.wait_for(self._get_filings(ticker), self._timeout_s)
        except FilingsError:
            raise
        except TimeoutError as e:
            raise FilingsError(f"SEC EDGAR timed out for {ticker}") from e
        except Exception as e:  # malformed JSON or HTML, disk errors
            reason = public_reason(e, log, f"EDGAR for {ticker}")
            raise FilingsError(f"EDGAR failed for {ticker} ({reason})") from e

    async def get_document(self, accession: str) -> FilingDocument:
        cached = await asyncio.to_thread(self._cache.get_filing, accession)
        if cached is None:
            raise FilingsNotFound(f"filing {accession} is not in the cache")
        cached = await self._reparse_if_old(accession, cached)
        ref = FilingRef.model_validate_json(cached.meta)
        sections = [Section.model_validate(s) for s in json.loads(cached.parsed)]
        return FilingDocument(**ref.model_dump(), sections=sections)

    async def _get_filings(self, ticker: str) -> FilingsBundle:
        cik = await self._lookup_cik(ticker)
        submissions = await self._get_json(SUBMISSIONS_URL.format(cik=cik))
        refs, warnings = self._select(ticker, cik, submissions)

        filings = []
        for ref in refs:
            try:
                filings.append(await self._load(ref))
            except FilingsError as e:
                warnings.append(f"{ref.form} filed {ref.filing_date} unavailable: {e}")
        if not filings:
            raise FilingsError(f"no filing could be loaded for {ticker}: {'; '.join(warnings)}")

        facts = await self._get_facts(cik, max(r.report_date for r in refs), warnings)
        return FilingsBundle(
            ticker=ticker.upper(),
            cik=cik,
            company_name=submissions.get("name") or ticker.upper(),
            filings=filings,
            facts=facts,
            warnings=warnings,
        )

    async def _get_json(self, url: str) -> Any:
        body = await asyncio.to_thread(self._cache.get_response, url, self._metadata_ttl_s)
        if body is not None:
            return json.loads(body)
        body = await self._client.get(url)
        data = json.loads(body)  # parse first, so a broken response is not cached
        await asyncio.to_thread(self._cache.put_response, url, body)
        return data

    async def _lookup_cik(self, ticker: str) -> int:
        symbol = ticker.upper().replace(".", "-")  # BRK.B is BRK-B at SEC
        for row in (await self._get_json(TICKERS_URL)).values():
            if row["ticker"] == symbol:
                return int(row["cik_str"])
        raise FilingsNotFound(f"{ticker} is not in SEC's ticker list (not an SEC filer?)")

    def _select(
        self, ticker: str, cik: int, submissions: dict[str, Any]
    ) -> tuple[list[FilingRef], list[str]]:
        """Latest 10-K, plus the latest 10-Q if it covers a later period."""
        # `recent` always holds at least a year of filings, so the latest annual report is in it.
        recent = submissions["filings"]["recent"]
        latest: dict[str, FilingRef] = {}
        foreign: dt.date | None = None
        for form, accession, filed, period, document in zip(
            recent["form"],
            recent["accessionNumber"],
            recent["filingDate"],
            recent["reportDate"],
            recent["primaryDocument"],
            strict=True,
        ):
            if form in FOREIGN_FORMS:
                foreign = max(foreign or dt.date.min, dt.date.fromisoformat(filed))
            if form not in ("10-K", "10-Q") or not document or not period:
                continue
            ref = FilingRef(
                accession=accession,
                form=form,
                filing_date=filed,
                report_date=period,
                url=ARCHIVE_URL.format(
                    cik=cik, folder=accession.replace("-", ""), document=document
                ),
            )
            if form not in latest or ref.report_date > latest[form].report_date:
                latest[form] = ref

        annual, quarterly = latest.get("10-K"), latest.get("10-Q")
        if foreign and (annual is None or foreign > annual.filing_date):
            raise UnsupportedFiler(f"{ticker} files 20-F/40-F; only 10-K/10-Q filers are supported")
        if annual is None and quarterly is None:
            raise UnsupportedFiler(f"{ticker} has no 10-K or 10-Q at SEC")

        warnings = []
        if annual is None:
            warnings.append("no 10-K found (recent listing?); using the latest 10-Q only")
        elif self._now().date() - annual.filing_date > STALE_AFTER:
            warnings.append(f"latest 10-K is old (filed {annual.filing_date})")
        if annual and quarterly and quarterly.report_date <= annual.report_date:
            quarterly = None  # superseded by the annual report
        return [r for r in (annual, quarterly) if r], warnings

    async def _load(self, ref: FilingRef) -> Filing:
        cached = await asyncio.to_thread(self._cache.get_filing, ref.accession)
        if cached is None:
            content = await self._client.get(ref.url)
            parsed = await asyncio.to_thread(_parse, ref.form, content)
            cached = CachedFiling(ref.model_dump_json(), content, parsed, PARSER_VERSION)
            await asyncio.to_thread(self._cache.put_filing, ref.accession, cached)
        else:
            cached = await self._reparse_if_old(ref.accession, cached)

        sections = [Section.model_validate(s) for s in json.loads(cached.parsed)]
        return Filing(
            **ref.model_dump(),
            sections=[SectionRef(name=s.name, title=s.title, chars=len(s.text)) for s in sections],
        )

    async def _reparse_if_old(self, accession: str, cached: CachedFiling) -> CachedFiling:
        if cached.parser_version == PARSER_VERSION:
            return cached
        form = FilingRef.model_validate_json(cached.meta).form
        parsed = await asyncio.to_thread(_parse, form, cached.content)
        updated = CachedFiling(cached.meta, cached.content, parsed, PARSER_VERSION)
        await asyncio.to_thread(self._cache.put_filing, accession, updated)
        return updated

    async def _get_facts(
        self, cik: int, as_of: dt.date, warnings: list[str]
    ) -> CompanyFacts | None:
        url = FACTS_URL.format(cik=cik)
        try:
            facts = parse_company_facts(await self._get_json(url), url, as_of)
        except Exception as e:  # filings are still useful without the structured numbers
            own = isinstance(e, FilingsError)
            reason = str(e) if own else public_reason(e, log, "XBRL company facts")
            warnings.append(f"XBRL company facts unavailable: {reason}")
            return None
        core = ("revenue", "net_income", "total_assets")
        if missing := [m for m in core if m not in facts.metrics]:
            warnings.append(f"XBRL company facts lack: {', '.join(missing)}")
        return facts


def _parse(form: str, content: bytes) -> str:
    sections = extract_sections(form, html_to_text(content))
    if not sections:
        raise FilingsError(f"{form} document has no readable text")
    return json.dumps([s.model_dump() for s in sections])
