"""Small text helpers shared by the analysis and the gates: numerals, title case, slugs."""

from __future__ import annotations

import re
import unicodedata

ROMAN = r"[IVXLCDM]+"
ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
NUMBER_WORDS = {
    word: value
    for value, word in enumerate(
        "ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN "
        "FIFTEEN SIXTEEN SEVENTEEN EIGHTEEN NINETEEN TWENTY".split(),
        1,
    )
}
# A heading number: a Roman numeral, up to three digits, or a number word.
NUMERAL = rf"(?P<num>{ROMAN}|\d{{1,3}}|{'|'.join(NUMBER_WORDS)})"

# Words kept in lower case inside a title, in English and French.
SMALL_WORDS = frozenset(
    "a an and as at but by for in nor of on or the to with "
    "de du des la le les et à au aux en un une sur dans".split()
)
SLUG_LENGTH = 60


def roman_to_int(text: str) -> int | None:
    """'XIV' -> 14; None when the text is not a Roman numeral."""
    total, previous = 0, 0
    for ch in reversed(text.upper()):
        if ch not in ROMAN_VALUES:
            return None
        value = ROMAN_VALUES[ch]
        total = total - value if value < previous else total + value
        previous = max(previous, value)
    return total or None


def numeral_value(text: str) -> int | None:
    """The value of a heading number: '12', 'TWELVE' or 'XII' -> 12."""
    text = text.strip().upper()
    if text.isdigit():
        return int(text)
    if text in NUMBER_WORDS:
        return NUMBER_WORDS[text]
    return roman_to_int(text)


def squash_letters(text: str) -> str:
    """Letters and digits only, lower case and without accents: a key for loose comparison."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.lower()) if ch.isalnum())


def smart_title(text: str) -> str:
    """'THE PLANT MEN' -> 'The Plant Men'; text with lower case letters is kept as it is."""
    if any(ch.islower() for ch in text):
        return text.strip()
    words = text.strip().lower().split()
    return " ".join(
        word if i and word in SMALL_WORDS else word[:1].upper() + word[1:] for i, word in enumerate(words)
    )


def slugify(text: str) -> str:
    """A folder name: ASCII letters, digits and hyphens, 'book' when nothing is left."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:SLUG_LENGTH] or "book"


def is_caps_line(text: str) -> bool:
    """At least two letters, all of them capitals."""
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)
