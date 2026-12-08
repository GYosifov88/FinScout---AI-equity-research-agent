"""Fills `{F3}` placeholders. For a change, Python writes the direction from the sign.

`{F3}` prints a change with its verb ("grew 18.0%") and `{F3:noun}` as a noun phrase ("growth of
18.0%"), whichever the sentence needs. The model should leave the verb or noun to the
placeholder, but may not: a verb that repeats the
direction is absorbed, a noun phrase ("growth of") takes a bare number, and a word that
contradicts the sign is reported so that the claim is rejected.
"""

import re

from app.evidence.models import Figure

# The only group is the ID, so `findall` gives IDs.
PLACEHOLDER = re.compile(r"\{\s*([A-Za-z]+\d+)\s*(?::\s*(?:noun|verb)\s*)?\}")

_UP = "grew|rose|increased|climbed|gained|improved|expanded|widened|jumped|up|higher"
_DOWN = "fell|declined|decreased|dropped|shrank|narrowed|contracted|slid|down|lower"
_NEUTRAL = "changed|moved|was|were|is"
_VERB = re.compile(
    rf"\b(?:(?:has|have|had) )?(?P<verb>{_UP}|{_DOWN}|{_NEUTRAL})(?: by)? $", re.IGNORECASE
)
_NOUN = re.compile(
    r"\b(?P<noun>growth rate|CAGR|growth|change|increase|rise|gain|decrease|decline|drop|fall) "
    r"(?:of|was|were|is) $",
    re.IGNORECASE,
)
_BEFORE_NUMBER = re.compile(
    rf"\b(?P<word>{_UP}|{_DOWN}|increase|rise|gain|decrease|decline|drop|fall)"
    r"(?: (?:by|of|a|about|roughly|nearly|around|just|more than|less than))* [+$]?$",
    re.IGNORECASE,
)
_BARE_GROWTH = re.compile(r"(?P<noun>growth) $", re.IGNORECASE)
# Before a noun form, any of these would be written twice.
_BARE_NOUN = re.compile(
    r"\b(?P<noun>growth|change|increase|rise|gain|decrease|decline|drop|fall) $", re.IGNORECASE
)
_YEARLY = re.compile(" (?:a year|per year|annually)(?![a-z])", re.IGNORECASE)
# Wording that already says an amount is below zero.
_NEGATIVE = re.compile("(?:loss|negative(?: [a-z -]+?)?)(?: of| was)? $", re.IGNORECASE)
_SIDE = re.compile(r" (?P<side>above|below|relative to|from)\b", re.IGNORECASE)


def _contradicts(word: str, value: float) -> bool:
    word = word.lower()
    if re.fullmatch(f"{_UP}|increase|rise|gain|above", word):
        return value < 0
    if re.fullmatch(f"{_DOWN}|decrease|decline|drop|fall|below", word):
        return value > 0
    return False


def wrong_direction(before: str, value: float) -> str | None:
    """The word leading up to a typed number, if it contradicts the sign of `value`."""
    match = _BEFORE_NUMBER.search(before)
    return match["word"] if match and _contradicts(match["word"], value) else None


def fill(text: str, figures: dict[str, Figure]) -> tuple[str, list[str]]:
    """The text with every placeholder filled, and any direction words that are wrong.

    Every placeholder must name a figure in `figures`.
    """
    out, wrong, done = "", [], 0
    for match in PLACEHOLDER.finditer(text):
        figure = figures[match[1]]
        out += text[done : match.start()]
        done = match.end()
        word = None
        # A verb already typed wins over the noun form: "grew {F3:noun}" is "grew 18.0%".
        as_noun = match[0].rstrip("} ").endswith("noun") and not _VERB.search(out)
        if figure.style == "position":  # "58.5% below" the reference that follows
            written = figure.words
            if side := _SIDE.match(text, done):
                word, done = side["side"], side.end()
        elif figure.words is None:
            written = figure.display
            if figure.value < 0 and _NEGATIVE.search(out):
                written = written.lstrip("-")  # not "a loss of -$11.4B"
        elif noun := _NOUN.search(out):
            word = noun["noun"]
            # "a decline of 3.0%", but "growth of -3.0%" keeps its sign.
            falling = _contradicts(word, 1)
            written = figure.display.lstrip("+-" if falling else "+")
        elif bare := (_BARE_NOUN if as_noun else _BARE_GROWTH).search(out):
            word = bare["noun"]
            falling = _contradicts(word, 1)
            written = f"of {figure.display.lstrip('+-' if falling else '+')}"
        elif as_noun:
            written = figure.noun
            if figure.style == "annual" and (repeat := _YEARLY.match(text, done)):
                done = repeat.end()
        else:
            written = figure.words
            if verb := _VERB.search(out):
                word, out = verb["verb"], out[: verb.start()]
            if figure.style == "annual" and (repeat := _YEARLY.match(text, done)):
                done = repeat.end()  # the phrase already ends "a year"
        if word and _contradicts(word, figure.value):
            wrong.append(f'"{word}" for {figure.id}')
        out += written
    return out + text[done:], wrong
