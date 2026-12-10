import re
from datetime import date

import pandas as pd
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.graph.graph import build_graph as build_full_graph
from app.graph.report import DISCLAIMER
from app.llm.schemas import Claim, ClaimReview, DataRequest
from app.llm.structured import LLMError
from app.tools.filings import FilingsError
from app.tools.rag import ChromaRetriever
from tests.edgar_fakes import FakeSec, edgar_provider
from tests.edgar_fixtures import ANNUAL
from tests.fakes import provider
from tests.llm_fakes import (
    FakeLLM,
    analyst_llm,
    critic_llm,
    critique,
    planner_llm,
)
from tests.rag_fakes import WordHashEmbedder
from tests.test_structured import SECRET, broken_llm


@pytest.fixture
def build_graph(tmp_path):
    def build(
        market,
        saver=None,
        sec=None,
        embedder=None,
        planner=None,
        analyst=None,
        reviser=None,
        critic=None,
        filings=None,
        **options,
    ):
        retriever = ChromaRetriever(tmp_path / "chroma", embedder or WordHashEmbedder())
        return build_full_graph(
            market,
            filings or edgar_provider(tmp_path, sec),
            retriever,
            planner or planner_llm(),
            analyst or analyst_llm(),
            reviser or analyst_llm(),
            critic or critic_llm(),
            saver,
            **options,
        )

    return build


def request(ticker="AAPL", **extra) -> dict:
    return {"ticker": ticker, "as_of_date": date.today().isoformat(), **extra}


async def test_graph_puts_market_data_and_source_in_state(build_graph):
    out = await build_graph(provider()).ainvoke(request())
    assert out["status"] == "completed"
    assert out["market_data"]["price"]["last_close_date"] == "2026-12-02"
    assert out["filings"][0]["accession"] == ANNUAL
    assert "text" not in out["filings"][0]["sections"][0]  # references only
    assert out["company_facts"]["metrics"]["revenue"]["annual"][-1]["value"] == 478_834_000_000
    assert len(out["sources"]) == 3  # Yahoo, the 10-K, company facts
    assert "10-K for 2026-09-26" in out["final_report"]
    assert "**Revenue was $478.8B. [F1]**" in out["final_report"]
    assert "- The filing describes the business. [P1]" in out["final_report"]
    assert "- F1: Revenue, fiscal year ended 2026-09-26: $478.8B (S1)" in out["final_report"]
    assert "## Bull case\n_No supported claims._" in out["final_report"]
    assert "{F" not in out["final_report"]
    assert [u["node"] for u in out["usage"]] == ["planner", "analyst", "critic"]
    assert out["critique"]["verdict"] == "pass"
    passage = out["retrieved"][0]
    assert passage["accession"] == ANNUAL
    assert passage["url"] in out["sources"]
    assert passage["section"] == "business"  # the first question targets it
    assert DISCLAIMER in out["final_report"]
    assert out["revision_count"] == 0


async def test_source_outage_degrades_the_report(build_graph):
    out = await build_graph(provider(error=RuntimeError("down"))).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "market data unavailable" in out["errors"][0]
    assert "market_data" not in out
    assert DISCLAIMER in out["final_report"]


async def test_unsupported_security_fails_clearly(build_graph):
    sec, planner = FakeSec(), planner_llm()
    graph = build_graph(provider(info={"quoteType": "ETF"}), sec=sec, planner=planner)
    out = await graph.ainvoke(request("SPY"))
    assert out["status"] == "failed"
    assert "only company shares" in out["final_report"]
    assert sec.requests == []  # a failed run skips the filings
    assert planner.calls == []  # and costs nothing
    assert DISCLAIMER in out["final_report"]


async def test_unknown_ticker_fails(build_graph):
    graph = build_graph(provider(info={}, history=pd.DataFrame()))
    assert (await graph.ainvoke(request("ZZZZQ")))["status"] == "failed"


async def test_past_as_of_date_is_rejected_without_fetching(build_graph):
    symbols: list[str] = []
    out = await build_graph(provider(symbols=symbols)).ainvoke(request(as_of_date="2020-01-01"))
    assert out["status"] == "failed"
    assert symbols == []


async def test_foreign_filer_fails_the_run(build_graph):
    body = b'{"filings": {"recent": {"form": ["20-F"], "filingDate": ["2026-04-01"],'
    body += b'"reportDate": ["2025-12-31"], "accessionNumber": ["a"], "primaryDocument": ["d"]}}}'
    out = await build_graph(provider(), sec=FakeSec({"submissions": body})).ainvoke(request())
    assert out["status"] == "failed"
    assert "20-F" in out["final_report"]


async def test_edgar_outage_keeps_market_data(build_graph):
    out = await build_graph(provider(), sec=FakeSec({"sec.gov": 503})).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert out["errors"][0].startswith("filings unavailable")
    assert "market_data" in out
    assert "filings" not in out
    assert out["retrieved"] == []


async def test_second_run_downloads_and_embeds_nothing(build_graph):
    first = await build_graph(provider()).ainvoke(request())
    sec, embedder = FakeSec(), WordHashEmbedder()
    second = await build_graph(provider(), sec=sec, embedder=embedder).ainvoke(request())
    assert sec.requests == []
    assert embedder.passages_embedded == 0
    assert second["retrieved"] == first["retrieved"]


async def test_embedding_failure_keeps_filings_and_facts(build_graph):
    class Broken(WordHashEmbedder):
        def count_tokens(self, text):
            raise OSError("model download failed")

    out = await build_graph(provider(), embedder=Broken()).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "could not index the 10-K" in out["errors"][0]
    assert out["retrieved"] == []
    assert out["filings"] and out["company_facts"]


async def test_checkpoint_survives_reopen(build_graph, tmp_path):
    db = str(tmp_path / "cp.sqlite")
    cfg = {"configurable": {"thread_id": "t1"}}
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await build_graph(provider(), saver).ainvoke(request(), cfg)
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        state = await build_graph(provider(), saver).aget_state(cfg)
    assert state.values["status"] == "completed"
    assert state.values["market_data"]["currency"] == "USD"


async def test_analyst_sees_precomputed_figures_and_labelled_passages(build_graph):
    analyst = analyst_llm()
    out = await build_graph(provider(), analyst=analyst).ainvoke(request())
    [(system, user)] = analyst.calls
    assert "Never calculate" in system
    assert "| Revenue, change from a year earlier |" in user
    assert ":noun}: growth of " in user
    assert '<passage id="P1" source="10-K for the period ended 2026-09-26' in user
    assert user.count("<passage id=") == len(out["retrieved"])


async def test_analyst_failure_fails_the_run(build_graph):
    out = await build_graph(provider(), analyst=FakeLLM(LLMError("timed out"))).ainvoke(request())
    assert out["status"] == "failed"
    assert "analyst unavailable: timed out" in out["final_report"]
    assert out["figures"]
    assert DISCLAIMER in out["final_report"]


async def test_a_library_error_reaches_neither_the_errors_nor_the_report(build_graph, monkeypatch):
    out = await build_graph(provider(), analyst=broken_llm(monkeypatch)).ainvoke(request())

    assert out["status"] == "failed"
    assert any("model call failed (PermissionError)" in e for e in out["errors"])
    shown = "\n".join([*out["errors"], out["final_report"]])
    for detail in ("sk-proj", "C:\\Users", SECRET):
        assert detail not in shown


# --- The self-correction loop ----------------------------------------------

INVENTED = Claim(text="Revenue will reach $999 billion.", evidence=["F1"])
CORRECTED = Claim(text="Revenue was {F1} in the latest fiscal year.", evidence=["F1"])


def nodes_run(out: dict) -> list[str]:
    return [u["node"] for u in out["usage"]]


async def test_planted_fake_number_is_caught_and_revised(build_graph):
    analyst, reviser = analyst_llm(bull=[INVENTED]), analyst_llm(bull=[CORRECTED])
    critic = critic_llm()  # approves everything, and still cannot let the number through
    out = await build_graph(provider(), analyst=analyst, reviser=reviser, critic=critic).ainvoke(
        request()
    )
    assert out["status"] == "completed"
    assert out["revision_count"] == 1
    assert nodes_run(out) == ["planner", "analyst", "critic", "analyst", "critic"]
    assert "999" not in out["final_report"]
    assert "in the latest fiscal year. [F1]" in out["final_report"]
    assert len(analyst.calls) == 1
    [(_, prompt)] = reviser.calls
    assert f"bull.0 [F1]: {INVENTED.text}" in prompt
    assert "bull.0 (automatic check): numbers not found in the cited evidence: 999" in prompt


async def test_noun_form_passes_the_check_and_reads_in_the_report(build_graph):
    analyst = analyst_llm()
    await build_graph(provider(), analyst=analyst).ainvoke(request())
    [(_, user)] = analyst.calls
    [fid] = re.findall(
        r"^(F\d+) \| Revenue, change from a year earlier \| fiscal year ended", user, re.MULTILINE
    )
    claim = Claim(text=f"Cash held up alongside revenue {{{fid}:noun}}.", evidence=[fid])
    out = await build_graph(provider(), analyst=analyst_llm(bull=[claim])).ainvoke(request())
    assert out["status"] == "completed"
    assert out["draft_issues"] == []
    assert re.search(
        rf"alongside revenue (growth|decline) of \d+\.\d%\. \[{fid}\]", out["final_report"]
    )


async def test_critic_feedback_reaches_the_revision(build_graph):
    issue = ClaimReview(claim="business.0", problem="unsupported", fix="P1 is about phones.")
    gap = "The latest quarter is missing."
    reviser = analyst_llm()
    critic = critic_llm(critique(claim_issues=[issue], coverage_gaps=[gap]), critique())
    out = await build_graph(provider(), reviser=reviser, critic=critic).ainvoke(request())
    assert out["status"] == "completed"
    assert out["revision_count"] == 1
    [(_, prompt)] = reviser.calls
    assert "business.0 (unsupported): P1 is about phones." in prompt
    assert f"missing from the thesis: {gap}" in prompt


async def test_data_gap_searches_the_filings_for_the_request(build_graph):
    wanted = DataRequest(
        question="legal proceedings and litigation", section="risk_factors", reason="no detail"
    )
    sec, reviser = FakeSec(), analyst_llm()
    issue = ClaimReview(claim="business.0", problem="unsupported", fix="Say what P1 says.")
    critic = critic_llm(critique(claim_issues=[issue], data_requests=[wanted]), critique())
    graph = build_graph(provider(), sec=sec, reviser=reviser, critic=critic, top_k=1)
    nodes, held = [], []
    async for mode, event in graph.astream(request(), stream_mode=["updates", "values"]):
        if mode == "values":
            out = event
        else:
            nodes += list(event)
            held += [e["retrieved"] for e in event.values() if "retrieved" in e]
    assert nodes[-6:] == ["critic", "fetch_filings", "retrieve", "analyst", "critic", "finalize"]
    before, after = held
    assert after[: len(before)] == before  # cited IDs keep pointing at the same passages
    [added] = after[len(before) :]
    assert wanted.question in added["questions"]
    assert out["searches"] == [{"question": wanted.question, "found": 1}]
    assert out["data_requests"] == []
    assert out["revision_count"] == 1
    assert out["status"] == "completed"
    [(_, prompt)] = reviser.calls
    assert f"{wanted.question}: 1 new passages" in prompt
    assert f'<passage id="P{len(after)}"' in prompt
    assert f"- {wanted.question} (1 new passages)" in critic.calls[-1][1]


async def test_cap_removes_unverified_numbers_and_lists_open_issues(build_graph):
    disputed_number = Claim(text="Profit was {F1}.", evidence=["F1"])
    disputed_words = Claim(text="Demand is unstoppable.", evidence=["P1"])
    draft = {"bull": [INVENTED, disputed_number], "bear": [disputed_words]}
    review = critique(
        claim_issues=[
            ClaimReview(claim="bull.1", problem="unsupported", fix="F1 is revenue, not $5bn."),
            ClaimReview(claim="bear.0", problem="overclaim", fix="P1 does not say 100% of it."),
        ],
        coverage_gaps=["Margins are not discussed."],
    )
    reviser = analyst_llm(**draft)
    out = await build_graph(
        provider(), analyst=analyst_llm(**draft), reviser=reviser, critic=critic_llm(review)
    ).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert out["revision_count"] == 2
    assert len(reviser.calls) == 2
    assert nodes_run(out).count("critic") == 3
    report = out["final_report"]
    assert "999" not in report
    assert "Profit was" not in report  # a numeric claim the review disputes goes too
    assert "$5bn" not in report and "100%" not in report  # nor numbers from the review
    assert "- Demand is unstoppable. [P1] _(disputed, see Issues)_" in report
    assert "removed a bull claim that failed the evidence check" in report
    assert "removed a bull claim with a number the review found unsupported" in report
    assert 'disputed bear claim "Demand is unstoppable." (overclaim)' in report
    assert "not covered: Margins are not discussed." in report
    assert DISCLAIMER in report


async def test_gaps_are_listed_as_open_issues_without_a_revision(build_graph):
    wanted = DataRequest(question="segment results", section="mdna", reason="missing")
    review = critique(coverage_gaps=["Margins are not discussed."], data_requests=[wanted])
    reviser = analyst_llm()
    out = await build_graph(provider(), reviser=reviser, critic=critic_llm(review)).ainvoke(
        request()
    )
    assert out["revision_count"] == 0
    assert reviser.calls == []
    assert nodes_run(out) == ["planner", "analyst", "critic"]
    assert out["status"] == "completed"
    assert "## Issues" in out["final_report"]
    assert "not covered: Margins are not discussed." in out["final_report"]
    assert "further evidence wanted: segment results" in out["final_report"]
    assert "disputed" not in out["final_report"]
    assert out["errors"] == [
        "not covered: Margins are not discussed.",
        "further evidence wanted: segment results",
    ]


@pytest.mark.parametrize(
    ("claim", "review", "listed"),
    [
        (  # a number the check rejects is removed
            INVENTED,
            None,
            "removed a bull claim that failed the evidence check",
        ),
        (  # a number the review disputes is removed
            CORRECTED,
            "unsupported",
            "removed a bull claim with a number the review found unsupported",
        ),
        (  # a disputed claim without a number stays, marked
            Claim(text="Demand is unstoppable.", evidence=["P1"]),
            "overclaim",
            'disputed bull claim "Demand is unstoppable."',
        ),
    ],
)
async def test_a_substantive_problem_at_the_cap_is_a_warning(build_graph, claim, review, listed):
    issues = [ClaimReview(claim="bull.0", problem=review, fix="Say less.")] if review else []
    graph = build_graph(
        provider(),
        analyst=analyst_llm(bull=[claim]),
        critic=critic_llm(critique(claim_issues=issues)),
        max_revisions=0,
    )
    out = await graph.ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert listed in out["final_report"]


async def test_gaps_do_not_hide_missing_data(build_graph):
    review = critique(coverage_gaps=["Margins are not discussed."])
    graph = build_graph(provider(), sec=FakeSec({"sec.gov": 503}), critic=critic_llm(review))
    out = await graph.ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "not covered: Margins are not discussed." in out["final_report"]


async def test_placeholders_in_review_text_are_filled_under_issues(build_graph):
    claim = Claim(text="Demand is unstoppable.", evidence=["P1"])
    review = critique(
        claim_issues=[
            ClaimReview(claim="bull.0", problem="overclaim", fix="Do not say fell {F1}; see {P1}."),
            ClaimReview(claim="bull.9", problem="unsupported", fix="{F999} is not 7%."),
        ],
        coverage_gaps=["What {F1} means is not discussed."],
        data_requests=[DataRequest(question="drivers of {F1}", section="mdna", reason="missing")],
    )
    graph = build_graph(
        provider(),
        analyst=analyst_llm(bull=[claim]),
        critic=critic_llm(review),
        max_revisions=0,
    )
    report = (await graph.ainvoke(request()))["final_report"]
    assert "(overclaim): Do not say fell $478.8B; see P1." in report
    assert "review: F999 is not [number]." in report  # typed numbers are still blanked
    assert "not covered: What $478.8B means is not discussed." in report
    assert "further evidence wanted: drivers of $478.8B" in report
    assert "{" not in report


async def test_the_summary_gives_the_digest_its_fields(build_graph):
    out = await build_graph(provider()).ainvoke(request())

    assert out["summary"] == {
        "headline": "Revenue was $478.8B.",
        "confidence": 0.8,
        "top_risk": "The filing describes the business.",
        "filing_url": max(out["filings"], key=lambda f: f["report_date"])["url"],
    }


async def test_the_summary_leaves_out_what_the_report_removed(build_graph):
    graph = build_graph(
        provider(), analyst=analyst_llm(headline=INVENTED, risks=[INVENTED]), max_revisions=0
    )

    summary = (await graph.ainvoke(request()))["summary"]

    assert (summary["headline"], summary["top_risk"]) == (None, None)


async def test_the_summary_prefers_an_undisputed_risk_and_marks_a_disputed_one(build_graph):
    first = Claim(text="Supply could be disrupted.", evidence=["P1"])
    second = Claim(text="Competition is strong.", evidence=["P1"])
    review = critique(
        claim_issues=[ClaimReview(claim="risks.0", problem="overclaim", fix="Soften it.")]
    )

    async def top_risk(risks):
        graph = build_graph(
            provider(),
            analyst=analyst_llm(risks=risks),
            critic=critic_llm(review),
            max_revisions=0,
        )
        return (await graph.ainvoke(request()))["summary"]["top_risk"]

    assert await top_risk([first, second]) == "Competition is strong."
    assert await top_risk([first]) == "Supply could be disrupted. (disputed)"


async def test_the_thesis_has_every_section_without_evidence_ids(build_graph):
    thesis = (await build_graph(provider()).ainvoke(request()))["thesis"]

    assert thesis["headline"] == "Revenue was $478.8B."
    assert {s["title"]: s["claims"] for s in thesis["sections"]} == {
        "What the company does": ["The filing describes the business."],
        "Recent trend": ["Revenue was $478.8B."],
        "Bull case": [],
        "Bear case": [],
        "Key risks": ["The filing describes the business."],
        "Valuation in context": [],
    }


async def test_the_thesis_drops_removed_claims_and_marks_disputed_ones(build_graph):
    disputed = Claim(text="Supply could be disrupted.", evidence=["P1"])
    review = critique(
        claim_issues=[ClaimReview(claim="risks.0", problem="overclaim", fix="Soften it.")]
    )
    graph = build_graph(
        provider(),
        analyst=analyst_llm(bull=[INVENTED], risks=[disputed]),
        critic=critic_llm(review),
        max_revisions=0,
    )

    thesis = (await graph.ainvoke(request()))["thesis"]

    claims = {s["title"]: s["claims"] for s in thesis["sections"]}
    assert claims["Bull case"] == []
    assert claims["Key risks"] == ["Supply could be disrupted. (disputed)"]
    assert thesis["warnings"] == [
        "Bull case: 1 claim removed (failed the evidence check)",
        "Key risks: 1 claim disputed (overclaim)",
    ]


async def test_coverage_gaps_alone_give_the_thesis_no_warnings(build_graph):
    review = critique(
        coverage_gaps=["Margins are not discussed."],
        data_requests=[DataRequest(question="segment results", section="mdna", reason="missing")],
    )

    out = await build_graph(provider(), critic=critic_llm(review)).ainvoke(request())

    assert out["errors"]  # the full report still lists them
    assert out["thesis"]["warnings"] == []


async def test_repeated_problems_in_a_section_share_a_warning(build_graph):
    graph = build_graph(provider(), analyst=analyst_llm(bull=[INVENTED, INVENTED]), max_revisions=0)

    thesis = (await graph.ainvoke(request()))["thesis"]

    assert thesis["warnings"] == ["Bull case: 2 claims removed (failed the evidence check)"]


async def test_revision_limit_is_configurable(build_graph):
    graph = build_graph(provider(), analyst=analyst_llm(bull=[INVENTED]), max_revisions=0)
    out = await graph.ainvoke(request())
    assert out["revision_count"] == 0
    assert out["status"] == "completed_with_warnings"
    assert "999" not in out["final_report"]


async def test_failed_revision_publishes_the_checked_part_of_the_first_draft(build_graph):
    graph = build_graph(
        provider(),
        analyst=analyst_llm(bull=[INVENTED]),
        reviser=FakeLLM(LLMError("timed out")),
    )
    out = await graph.ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "999" not in out["final_report"]
    assert "revision unavailable: timed out" in out["final_report"]
    assert "**Revenue was $478.8B. [F1]**" in out["final_report"]
    assert nodes_run(out) == ["planner", "analyst", "critic"]


async def test_unavailable_critic_is_stated_in_the_report(build_graph):
    out = await build_graph(provider(), critic=FakeLLM(LLMError("rate limited"))).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert out["revision_count"] == 0
    assert "support and coverage were not checked: rate limited" in out["final_report"]


async def test_sec_outage_during_a_requested_search_keeps_the_draft(build_graph, tmp_path):
    class Flaky:
        def __init__(self):
            self.real, self.down = edgar_provider(tmp_path), False

        async def get_filings(self, ticker):
            if self.down:
                raise FilingsError("503")
            return await self.real.get_filings(ticker)

        async def get_document(self, accession):
            return await self.real.get_document(accession)

    filings = Flaky()
    wanted = DataRequest(question="liquidity", section="mdna", reason="missing")

    def review(_):
        filings.down = True
        issue = ClaimReview(claim="business.0", problem="overclaim", fix="Say less.")
        return critique(claim_issues=[issue], data_requests=[wanted])

    out = await build_graph(provider(), filings=filings, critic=FakeLLM(review)).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "further evidence wanted: liquidity" in out["final_report"]
    assert "**Revenue was $478.8B. [F1]**" in out["final_report"]
    assert out["errors"].count("filings unavailable: 503") == 1  # both loops hit it
