"""A figure is one citable number, reported or derived, with its period and formatting."""

from typing import Literal

from pydantic import BaseModel, Field

# percent: a level such as a margin; change: a signed relative change; points: the difference
# between two percentages. All three hold fractions (0.12 = 12%), as the data tools do.
Unit = Literal["money", "per_share", "shares", "percent", "change", "points", "multiple", "number"]
# How a change reads: growth "grew/declined", move "rose/fell", annual adds "a year",
# position "above/below" a reference price.
Style = Literal["growth", "move", "annual", "position"]


class Figure(BaseModel):
    id: str
    label: str
    period: str
    value: float
    unit: Unit
    currency: str | None = None
    display: str  # the only form in which the number reaches the report
    source_url: str
    inputs: list[str] = Field(default_factory=list)  # IDs this was computed from; empty if reported
    style: Style | None = None  # only for changes; None follows the unit

    @property
    def words(self) -> str | None:
        """A change as it reads in a sentence, direction taken from the sign."""
        if self.unit not in ("change", "points"):
            return None
        size, flat, style = self._change()
        if style == "position":
            return "level with" if flat else f"{size} {'above' if self.value > 0 else 'below'}"
        if flat:
            return "was flat"
        up, down = ("rose", "fell") if style == "move" else ("grew", "declined")
        yearly = " a year" if style == "annual" else ""
        return f"{up if self.value > 0 else down} {size}{yearly}"

    @property
    def noun(self) -> str | None:
        """The same change as a noun phrase ("growth of 18.0%"); a position has none."""
        if self.unit not in ("change", "points"):
            return None
        size, flat, style = self._change()
        if style == "position":
            return None
        if flat:
            return f"change of {size}"
        up, down = ("rise", "fall") if style == "move" else ("growth", "decline")
        yearly = " a year" if style == "annual" else ""
        return f"{up if self.value > 0 else down} of {size}{yearly}"

    def _change(self) -> tuple[str, bool, Style]:
        """The unsigned size as written, whether it rounds to nothing, and how it reads."""
        size = f"{abs(self.value) * 100:.1f}"
        flat = size == "0.0"
        size += "%" if self.unit == "change" else " points"
        return size, flat, self.style or ("move" if self.unit == "points" else "growth")


_SCALES = ((1e12, "T", 2), (1e9, "B", 1), (1e6, "M", 1))


def _scaled(value: float) -> str:
    for size, suffix, decimals in _SCALES:
        if value >= size:
            return f"{value / size:.{decimals}f}{suffix}"
    return f"{value:,.0f}"


def format_value(value: float, unit: Unit, currency: str | None = None) -> str:
    symbol = "$" if currency == "USD" else f"{currency} " if currency else ""
    sign = "-" if value < 0 else ""
    match unit:
        case "money":
            return f"{sign}{symbol}{_scaled(abs(value))}"
        case "per_share":
            return f"{sign}{symbol}{abs(value):,.2f}"
        case "shares":
            return f"{_scaled(value)} shares"
        case "percent":
            return f"{value * 100:.1f}%"
        case "change":
            return f"{value * 100:+.1f}%"
        case "points":
            return f"{value * 100:+.1f} percentage points"
        case "multiple":
            return f"{value:.2f}x"
        case "number":
            return f"{value:.2f}"
