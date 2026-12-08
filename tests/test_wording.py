import pytest

from app.evidence.models import Figure
from app.evidence.wording import fill


def figure(fid, value, unit="change", style=None, display="") -> Figure:
    return Figure(
        id=fid,
        label="x",
        period="p",
        value=value,
        unit=unit,
        style=style,
        display=display or f"{value * 100:+.1f}%",
        source_url="u",
    )


FIGURES = {
    f.id: f
    for f in (
        figure("F1", 0.151),
        figure("F2", -0.03),
        figure("F3", 0.019, "points"),
        figure("F4", -0.035, style="position"),
        figure("F5", 0.077, style="annual"),
        figure("F6", -0.19, style="move"),
        figure("F7", 0.0001),
        figure("F8", 0.488, "percent", display="48.8%"),
        figure("F9", -11.4e9, "money", display="-$11.4B"),
    )
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Revenue {F1}.", "Revenue grew 15.1%."),
        ("Net income {F2}.", "Net income declined 3.0%."),
        ("Gross margin {F3}.", "Gross margin rose 1.9 points."),
        ("The shares {F6}.", "The shares fell 19.0%."),
        ("Revenue {F5} over three years.", "Revenue grew 7.7% a year over three years."),
        ("Revenue {F7}.", "Revenue was flat."),
        ("Gross margin was {F8}.", "Gross margin was 48.8%."),
        # a redundant verb is absorbed
        ("Revenue changed {F1}.", "Revenue grew 15.1%."),
        ("Revenue grew by {F1}.", "Revenue grew 15.1%."),
        ("Net income has fallen, and sales had changed {F2}.",
         "Net income has fallen, and sales declined 3.0%."),
        # noun phrases take a bare number
        ("Revenue growth of {F1} helped.", "Revenue growth of 15.1% helped."),
        ("Net income growth was {F2}.", "Net income growth was -3.0%."),
        ("After a decline of {F2}.", "After a decline of 3.0%."),
        ("A revenue CAGR of {F5}.", "A revenue CAGR of 7.7%."),
        ("Higher revenue growth {F1}.", "Higher revenue growth of 15.1%."),
        ("Revenue {F5} a year.", "Revenue grew 7.7% a year."),
        # the noun form
        ("It held alongside revenue {F1:noun}.", "It held alongside revenue growth of 15.1%."),
        ("Despite a net income { F2 : noun }.", "Despite a net income decline of 3.0%."),
        ("With a gross margin {F3:noun}.", "With a gross margin rise of 1.9 points."),
        ("After a share price {F6:noun}.", "After a share price fall of 19.0%."),
        ("Helped by revenue {F5:noun} a year.", "Helped by revenue growth of 7.7% a year."),
        ("With revenue {F7:noun}.", "With revenue change of 0.0%."),
        ("Revenue {F1:verb}.", "Revenue grew 15.1%."),
        # words the noun form already carries are not doubled
        ("Revenue growth {F1:noun}.", "Revenue growth of 15.1%."),
        ("Revenue growth of {F1:noun}.", "Revenue growth of 15.1%."),
        ("After a decline {F2:noun}.", "After a decline of 3.0%."),
        ("Revenue grew {F1:noun}.", "Revenue grew 15.1%."),
        # figures with one form ignore the suffix
        ("Gross margin was {F8:noun}.", "Gross margin was 48.8%."),
        ("It closed {F4:noun} its high.", "It closed 3.5% below its high."),
        # an amount already described as negative loses its minus sign
        ("A net loss of {F9}.", "A net loss of $11.4B."),
        ("Negative free cash flow of {F9}.", "Negative free cash flow of $11.4B."),
        ("It was negative {F9}.", "It was negative $11.4B."),
        ("Net income was {F9}.", "Net income was -$11.4B."),
        # positions
        ("It closed {F4} its high.", "It closed 3.5% below its high."),
        ("It was {F4} relative to its high.", "It was 3.5% below its high."),
        ("It was {F4} below its high.", "It was 3.5% below its high."),
    ],
)  # fmt: skip
def test_changes_read_naturally(text, expected):
    assert fill(text, FIGURES) == (expected, [])


@pytest.mark.parametrize(
    "text",
    [
        "Revenue fell {F1}.",
        "Net income grew {F2}.",
        "An increase of {F2}.",
        "A decline of {F1}.",
        "It closed {F4} above its high.",
        "After a decline {F1:noun}.",
        "Revenue fell {F1:noun}.",
    ],
)
def test_a_direction_word_against_the_sign_is_reported(text):
    _, wrong = fill(text, FIGURES)
    assert len(wrong) == 1
