"""Typography profiles, applied after the visible-text check (design D6).

Each profile has spacing rules (whitespace only, so the check would not notice them)
and character changes (quotes, dashes) that alter visible characters. The character
changes are listed in `Profile.character_changes` for the docs and the colophon.
Emphasis markers (EM_OPEN/EM_CLOSE) are treated as transparent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import regex

from gutenpub.blocks import MARKERS, Caption, LineBlock, Paragraph

if TYPE_CHECKING:
    from gutenpub.blocks import BookContent

NBSP = " "
NNBSP = " "  # narrow no-break space
OPENERS = set(" \t\n([{—–-/«“‘" + NBSP + NNBSP)

M = regex.escape(MARKERS)
DOUBLE_HYPHEN_RE = regex.compile(r"(?<!-)--(?!-)")


def _previous_visible(text: str, index: int) -> str | None:
    i = index - 1
    while i >= 0 and text[i] in MARKERS:
        i -= 1
    return text[i] if i >= 0 else None


def _next_visible(text: str, index: int) -> str | None:
    i = index + 1
    while i < len(text) and text[i] in MARKERS:
        i += 1
    return text[i] if i < len(text) else None


CLOSING_CONTEXT = set(" \t\n.,;:!?)]}»" + NBSP + NNBSP)


def curl_quotes(text: str) -> str:
    """Straight quotes -> curly. Existing curly quotes are left alone.

    A quote opens after a space, bracket or dash; after a dash it closes when nothing but a
    space or closing punctuation follows (an interrupted speech: `lamps—"`).
    """
    out = []
    for i, ch in enumerate(text):
        if ch in "\"'":
            prev, after = _previous_visible(text, i), _next_visible(text, i)
            opening = prev is None or prev in OPENERS
            if opening and prev in ("—", "–", "-") and (after is None or after in CLOSING_CONTEXT):
                opening = False  # e.g. an interrupted speech: `lamps—"`
            if ch == '"':
                out.append("“" if opening else "”")
            else:
                out.append("‘" if opening else "’")
        else:
            out.append(ch)
    return "".join(out)


def em_dashes(text: str) -> str:
    return DOUBLE_HYPHEN_RE.sub("—", text)


def apostrophes(text: str) -> str:
    return text.replace("'", "’")


# French spacing: NBSP inside guillemets and before ":", NNBSP before ; ! ?
FR_OPEN_GUILLEMET_RE = regex.compile(r"«[   ]*")
FR_CLOSE_GUILLEMET_RE = regex.compile(r"[   ]*»")
FR_TIGHT_PUNCT_RE = regex.compile(r"(?<=[^\s;:!?«" + M + r"]|[^\s;:!?«][" + M + r"]+)[   ]*([;!?])")
FR_COLON_RE = regex.compile(r"(?<=[^\s\d:" + M + r"]|[^\s\d:][" + M + r"]+)[   ]*:(?=[\s" + M + r"]|$)")
FR_DIALOGUE_RE = regex.compile(r"^([" + M + r"]*[—–])[  ]*(?=\S)")


def french_spacing(text: str) -> str:
    text = FR_OPEN_GUILLEMET_RE.sub("«" + NBSP, text)
    text = FR_CLOSE_GUILLEMET_RE.sub(NBSP + "»", text)
    text = FR_TIGHT_PUNCT_RE.sub(NNBSP + r"\1", text)
    text = FR_COLON_RE.sub(NBSP + ":", text)
    return FR_DIALOGUE_RE.sub(r"\1" + NBSP, text)


@dataclass(frozen=True)
class Profile:
    name: str
    spacing: tuple[Callable[[str], str], ...]
    characters: tuple[Callable[[str], str], ...]
    character_changes: tuple[str, ...]

    def apply(self, text: str) -> str:
        for rule in self.characters:
            text = rule(text)
        for rule in self.spacing:
            text = rule(text)
        return text


PROFILES: dict[str, Profile] = {
    "en": Profile(
        name="en",
        spacing=(),
        characters=(em_dashes, curl_quotes),
        character_changes=(
            "-- becomes an em dash (—)",
            "straight double quotes become curly quotes (“ ”)",
            "straight single quotes and apostrophes become curly (‘ ’)",
        ),
    ),
    "fr": Profile(
        name="fr",
        spacing=(french_spacing,),
        characters=(em_dashes, apostrophes),
        character_changes=(
            "-- becomes an em dash (—)",
            "straight apostrophes become typographic apostrophes (’)",
        ),
    ),
}


def apply_profile(content: BookContent, name: str) -> None:
    """Apply a profile in place to every heading and block of the book."""
    profile = PROFILES[name]
    for section in content.sections():
        if section.label:
            section.label = profile.apply(section.label)
        if section.title:
            section.title = profile.apply(section.title)
        for block in section.blocks:
            if isinstance(block, (Paragraph, Caption)):
                block.text = profile.apply(block.text)
            elif (
                isinstance(block, LineBlock) and block.kind != "preformatted"
            ):  # kept exactly as in the source
                block.rows = [profile.apply(row) if row else row for row in block.rows]
