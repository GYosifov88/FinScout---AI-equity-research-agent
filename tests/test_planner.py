from app.graph.planner import DEFAULT_PLAN, MAX_QUESTIONS, complete_plan, make_planner_node
from app.llm.structured import LLMError, Usage
from app.tools.retrieval import Query
from tests.llm_fakes import PLAN, FakeLLM


async def test_plan_keeps_the_target_section_of_each_question():
    llm = FakeLLM(PLAN)
    market = {"name": "Apple Inc.", "sector": "Technology", "industry": None}
    out = await make_planner_node(llm)({"ticker": "AAPL", "market_data": market})
    assert {(q["text"], q["section"]) for q in out["plan"]} == {
        (q.question, q.section) for q in PLAN.questions
    }
    assert out["usage"] == [
        {"node": "planner", "model": "fake-model", "input_tokens": 100, "output_tokens": 20}
    ]
    [(_, user)] = llm.calls
    assert user == "Ticker: AAPL\nName: Apple Inc.\nSector: Technology"


async def test_unavailable_model_falls_back_to_the_default_questions():
    llm = FakeLLM(LLMError("no key", Usage("fake-model", 5, 0)))
    out = await make_planner_node(llm)({"ticker": "AAPL", "errors": ["earlier"]})
    assert out["plan"] == [q.model_dump() for q in DEFAULT_PLAN]
    assert out["errors"][0] == "earlier"
    assert "default questions" in out["errors"][1]
    assert out["usage"][0]["input_tokens"] == 5  # a rejected answer is still billed


def test_a_section_left_out_is_covered():
    plan = complete_plan([Query(text="risk one", section="risk_factors")])
    assert [q.section for q in plan] == ["business", "mdna", "risk_factors"]
    assert plan[2].text == "risk one"


def test_capping_never_drops_the_only_question_of_a_section():
    proposed = [Query(text=f"risk {n}", section="risk_factors") for n in range(10)]
    proposed += [Query(text="margin", section="mdna"), Query(text="Margin ", section="mdna")]
    plan = complete_plan(proposed)
    assert len(plan) == MAX_QUESTIONS
    assert {q.section for q in plan} == {"business", "mdna", "risk_factors"}
    assert [q.text.strip().lower() for q in plan].count("margin") == 1
