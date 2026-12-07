"""Live check: run the whole graph for one ticker and show the plan, report and token use.

uv run python scripts/research.py AAPL

Calls OpenAI, so it costs money, mostly for the critic, which uses the flagship model.
"""

import asyncio
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import main as api
from app.api.schemas import ResearchRequest
from app.config import get_settings
from app.graph.graph import build_graph


def _show_review(update: dict, draft: dict) -> None:
    critique = update["critique"]
    print(
        f"verdict {critique['verdict']} -> {critique['route']} "
        f"(confidence {critique['confidence']})"
    )
    for issue in update["draft_issues"]:
        claims = draft[issue["section"]]
        claim = claims[issue["index"]] if isinstance(claims, list) else claims
        print(f"  CHECK {issue['section']}.{issue['index']}: {issue['problems']}")
        print(f"        {claim['text']}")
    for issue in critique["claim_issues"]:
        print(f"  CRITIC {issue['claim']} {issue['problem']}: {issue['fix']}")
    for gap in critique["coverage_gaps"]:
        print(f"  GAP {gap}")
    for request in critique["data_requests"]:
        print(f"  WANTS [{request['section']}] {request['question']}")


async def run(ticker: str) -> int:
    graph = build_graph(
        api.make_market_provider(),
        api.make_filings_provider(),
        api.make_retriever(),
        api.make_planner_llm(),
        api.make_analyst_llm(),
        api.make_revision_llm(),
        api.make_critic_llm(),
        top_k=get_settings().retrieval_top_k,
        max_revisions=get_settings().max_revisions,
    )
    request = {"ticker": ticker, "as_of_date": date.today().isoformat()}
    out = {}
    print("## Reviews")
    async for mode, event in graph.astream(request, stream_mode=["updates", "values"]):
        if mode == "values":
            out = event
        elif "critic" in event:
            _show_review(event["critic"], out["draft"])

    print("\n## Plan and what was retrieved for it")
    for query in out.get("plan", []):
        sections = [
            p["section"] for p in out.get("retrieved", []) if query["text"] in p["questions"]
        ]
        counts = ", ".join(f"{s} x{sections.count(s)}" for s in dict.fromkeys(sections))
        print(f"- [{query['section']}] {query['text']}\n    -> {counts or 'nothing'}")
    print(f"\n{out['final_report']}\n")
    for search in out.get("searches", []):
        print(f"SEARCHED {search['question']} -> {search['found']} new passages")
    for call in out.get("usage", []):
        print(
            f"{call['node']:8} {call['model']}: {call['input_tokens']} in, "
            f"{call['output_tokens']} out"
        )
    print(f"revisions: {out.get('revision_count', 0)}")
    print(f"status: {out['status']}")
    return 0 if out["status"] != "failed" else 1


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    return asyncio.run(run(ResearchRequest(ticker=sys.argv[1]).ticker))


if __name__ == "__main__":
    sys.exit(main())
