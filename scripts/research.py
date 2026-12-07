"""Live check: run the whole graph for one ticker and show the plan, report and token use.

uv run python scripts/research.py AAPL

Calls OpenAI, so it costs money (a few cents at most).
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


async def run(ticker: str) -> int:
    graph = build_graph(
        api.make_market_provider(),
        api.make_filings_provider(),
        api.make_retriever(),
        api.make_planner_llm(),
        api.make_analyst_llm(),
        top_k=get_settings().retrieval_top_k,
    )
    out = await graph.ainvoke({"ticker": ticker, "as_of_date": date.today().isoformat()})

    print("## Plan and what was retrieved for it")
    for query in out.get("plan", []):
        sections = [
            p["section"] for p in out.get("retrieved", []) if query["text"] in p["questions"]
        ]
        counts = ", ".join(f"{s} x{sections.count(s)}" for s in dict.fromkeys(sections))
        print(f"- [{query['section']}] {query['text']}\n    -> {counts or 'nothing'}")
    print(f"\n{out['final_report']}\n")
    for issue in out.get("draft_issues", []):
        claim = out["draft"][issue["section"]]
        claim = claim[issue["index"]] if isinstance(claim, list) else claim
        print(f"REJECTED {issue['section']}: {claim} -> {issue['problems']}")
    for call in out.get("usage", []):
        print(
            f"{call['node']:8} {call['model']}: {call['input_tokens']} in, "
            f"{call['output_tokens']} out"
        )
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
