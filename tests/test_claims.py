import pytest

from app.evidence.models import Figure
from app.llm.schemas import Claim, Thesis
from app.verification.claims import check_thesis, tidy

FIGURES = {
    "F1": Figure(
        id="F1",
        label="Share price change over 3 months",
        period="as of 2026-12-02",
        value=0.151,
        unit="change",
        display="+15.1%",
        source_url="u",
    )
}
PASSAGES = {
    "P1": {
        "text": "The Company released iPhone 17. Services net sales rose 14% to $109,158 "
        "million during 2026.",
        "form": "10-K",
        "report_date": "2026-09-26",
    }
}


def thesis(claim: Claim) -> Thesis:
    good = Claim(text="The price moved {F1}.", evidence=["F1"])
    return Thesis(
        headline=good, business=[], trend=[good, claim], bull=[], bear=[], risks=[], valuation=[]
    )


def problems(text: str, *evidence: str) -> str:
    issues = check_thesis(thesis(Claim(text=text, evidence=list(evidence))), FIGURES, PASSAGES)
    assert all((i.section, i.index) == ("trend", 1) for i in issues)
    return "; ".join(p for i in issues for p in i.problems)


@pytest.mark.parametrize(
    ("text", "evidence"),
    [
        ("The price moved {F1} over 3 months.", ["F1"]),
        ("It rallied with a price {F1:noun} over 3 months.", []),  # still a citation
        ("The price moved {F1}.", []),  # the placeholder is itself a citation
        ("Services net sales rose 14% to $109,158 million.", ["P1"]),
        ("The price moved +15.1% over 3 months.", ["F1"]),  # copied, not computed
        ("The iPhone 17 and A19 chip sit near the 52-week high noted in the 10-K.", ["P1"]),
        ("In fiscal 2026, as of December 2, 2026 (2026-12-02), demand held.", ["P1"]),
        ("Bracketed IDs are tolerated.", ["[P1]"]),
        ("The price moved about 15%.", ["F1"]),  # rounded to the written digits
        ("Services net sales reached $109.2 billion.", ["P1"]),  # another scale
    ],
)
def test_supported_claims_pass(text, evidence):
    assert problems(text, *evidence) == ""


@pytest.mark.parametrize(
    ("text", "evidence", "expected"),
    [
        ("Demand is strong.", [], "no evidence"),
        ("Demand is strong.", ["P9"], "unknown evidence: P9"),
        ("It moved {F7}.", ["F1"], "unknown evidence: F7"),
        ("With a move {F7:noun}.", ["F1"], "unknown evidence: F7"),
        ("With a price {F1:noun}%.", ["F1"], "a unit was typed around a placeholder"),
        ("With a price {F1:plural}.", ["F1"], "malformed"),
        ("It says {P1}.", ["P1"], "placeholders must name figures"),
        ("It moved {F1.", ["F1"], "malformed"),
        ("Services rose by 12%.", ["P1"], "12"),
        ("The price moved about 16%.", ["F1"], "16"),
        ("Services net sales reached $109.4 billion.", ["P1"], "109.4"),
        ("Services rose 14%.", ["F1"], "14"),  # the passage holding it is not cited
        ("It spent $2,000 on it.", ["P1"], "2,000"),
        ("  ", ["P1"], "empty"),
    ],
)
def test_unsupported_claims_are_reported(text, evidence, expected):
    assert expected in problems(text, *evidence)


def test_citation_marks_after_the_sentence_move_into_the_evidence():
    marked = Claim(text="Demand held. {P1} {F1}", evidence=[])
    cleaned = tidy(thesis(marked))
    assert cleaned.trend[1] == Claim(text="Demand held.", evidence=["P1", "F1"])
    assert cleaned.headline == thesis(marked).headline  # a value in the sentence stays
    assert check_thesis(cleaned, FIGURES, PASSAGES) == []
