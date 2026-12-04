"""Pure text extraction: filing HTML -> Business, Risk Factors and MD&A, else the whole document."""

import re
import warnings
from dataclasses import dataclass

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from app.tools.filings import Section, SectionName

# Bump when extraction changes, so cached filings are parsed again.
PARSER_VERSION = 2

_BREAK = chr(0xE000)  # private-use code point marking a block boundary
_SPACES = " \t\r\n\f\v" + chr(0xA0) + chr(0x200B)  # includes no-break and zero-width space
_BLOCK_TAGS = ["p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"]
_HIDDEN = re.compile(r"display\s*:\s*none", re.IGNORECASE)
_SEP = r"[\s.:()|\-–—]{0,12}"  # punctuation between "Item 7" and its title


def html_to_text(html: bytes) -> str:
    """One line per block element. Inline tags add nothing, as filings split words across them."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)  # inline XBRL is XHTML
        soup = BeautifulSoup(html, "lxml")
    for tag in soup(["head", "script", "style", "ix:header"]):
        tag.decompose()
    for tag in soup.find_all(style=_HIDDEN):
        if not tag.decomposed:
            tag.decompose()
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before(_BREAK)
        tag.append(_BREAK)
    for tag in soup.find_all("br"):
        tag.insert_before(_BREAK)
    for tag in soup.find_all(["td", "th"]):
        tag.append(" ")
    # Source newlines are ordinary whitespace; only block boundaries become lines.
    text = re.sub(f"[{re.escape(_SPACES)}]+", " ", soup.get_text())
    return re.sub(rf" ?(?:{_BREAK} ?)+", "\n", text).strip()


@dataclass(frozen=True)
class _Spec:
    name: SectionName
    title: str
    start: str
    end: str
    min_chars: int  # shorter matches are table-of-contents lines or "see page N" stubs
    required: bool = True


_SPECS: dict[str, list[_Spec]] = {
    "10-K": [
        # Some filers combine it with properties: "Items 1 and 2. Business and Properties".
        _Spec(
            "business",
            "Item 1. Business",
            rf"items?\s*1{_SEP}(?:(?:and|&)\s*2{_SEP})?business\b",
            r"item\s*(?:1a|1b|1c|2|3)\b",
            2000,
        ),
        _Spec(
            "risk_factors",
            "Item 1A. Risk Factors",
            rf"item\s*1a{_SEP}risk\s+factors",
            r"item\s*(?:1b|1c|2)\b",
            2000,
        ),
        _Spec(
            "mdna",
            "Item 7. Management's Discussion and Analysis",
            rf"item\s*7{_SEP}management.{{0,3}}s\s+discussion",
            r"item\s*(?:7a|8)\b",
            2000,
        ),
    ],
    "10-Q": [
        _Spec(
            "mdna",
            "Part I, Item 2. Management's Discussion and Analysis",
            rf"item\s*2{_SEP}management.{{0,3}}s\s+discussion",
            r"item\s*(?:3|4)\b",
            2000,
        ),
        # Often just "no material changes", or left out entirely.
        _Spec(
            "risk_factors",
            "Part II, Item 1A. Risk Factors",
            rf"item\s*1a{_SEP}risk\s+factors",
            r"item\s*(?:2|5|6)\b",
            150,
            required=False,
        ),
    ],
}


def _heading_positions(pattern: str, text: str) -> list[int]:
    regex = rf"^(?:part\s+i{{1,2}}{_SEP})?{pattern}"
    return [m.start() for m in re.finditer(regex, text, re.IGNORECASE | re.MULTILINE)]


def _find(spec: _Spec, text: str) -> str | None:
    """The longest start-to-next-end span, which skips table-of-contents entries."""
    ends = _heading_positions(spec.end, text)
    best = ""
    for start in _heading_positions(spec.start, text):
        end = next((e for e in ends if e > start), None)
        if end is not None and end - start > len(best):
            best = text[start:end].strip()
    return best if len(best) >= spec.min_chars else None


def extract_sections(form: str, text: str) -> list[Section]:
    """Found sections; adds the whole document when a required one cannot be located."""
    sections, missing = [], not _SPECS.get(form)
    for spec in _SPECS.get(form, []):
        if body := _find(spec, text):
            sections.append(Section(name=spec.name, title=spec.title, text=body))
        elif spec.required:
            missing = True
    if missing and text:
        sections.append(Section(name="full_document", title=f"{form} (whole document)", text=text))
    return sections
