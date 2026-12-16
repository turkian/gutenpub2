"""Anthologies and magazine issues: several works, each a title above a `By Author` line."""

from __future__ import annotations

from dataclasses import dataclass, field

import regex

from gutenpub.headings import HeadingGuess, SectionGuess, isolated
from gutenpub.source import Source
from gutenpub.text import is_caps_line, smart_title, squash_letters

BYLINE_RE = regex.compile(r"^\s*_?\s*[Bb]y\s+(?P<name>[A-Z][\w.'’ -]{1,60}?)\s*_?\s*$")
SEPARATOR_RE = regex.compile(r"^[\s*\-=_.·]+$")
NOT_A_TITLE_END = (".", ",", ";", ":", '"', "”", "'", "’", "?", "!", ")", "—", "-")
CONTENTS_ENTRY_RE = regex.compile(r"^\s*(?P<title>[A-Z][A-Z0-9'’ .,!?&-]{3,}?)\s{2,}\S")
MAX_TITLE_CHARS = 70
MAX_BLANKS_ABOVE_BYLINE = 2
MIN_WORKS = 2  # a single byline is a novel's title page


@dataclass
class WorkGuess:
    line: int
    heading_lines: int
    title: str
    author: str
    chapters: list[HeadingGuess] = field(default_factory=list)


def _looks_like_title(text: str) -> bool:
    return not (
        len(text) > MAX_TITLE_CHARS
        or text.endswith(NOT_A_TITLE_END)
        or SEPARATOR_RE.match(text)
        or text.startswith("[")
    )


def _title_lines_above(source: Source, byline: int, first: int) -> list[tuple[int, str]]:
    """Up to two title lines (a title and a subtitle) above a byline, nearest last."""
    above: list[tuple[int, str]] = []
    i, blanks = byline - 1, 0
    while i >= first and len(above) < 2:
        text = source.line(i).strip()
        if not text:
            blanks += 1
            if blanks > MAX_BLANKS_ABOVE_BYLINE:
                break
        elif not _looks_like_title(text):
            break
        else:
            above.insert(0, (i, text))
            blanks = 0
        i -= 1
    while above and not isolated(source, above[0][0], first):
        above.pop(0)  # the end of a paragraph, not a title
    return above


def find_works(source: Source, first: int, last: int) -> list[WorkGuess]:
    """Stories of an anthology or magazine: a title line (and maybe a subtitle) above a `By Author` line.

    Two bylines at least: a single one is a novel's title page.
    """
    works = []
    for n in range(first, last + 1):
        match = BYLINE_RE.match(source.line(n))
        if not match or not isolated(source, n, first):
            continue
        above = _title_lines_above(source, n, first)
        if not above:
            continue
        title = smart_title(above[0][1])
        if len(above) == 2:
            title = f"{title} ({smart_title(above[1][1])})"
        works.append(WorkGuess(above[0][0], len(above) + 1, title, match.group("name").strip()))
    return works if len(works) >= MIN_WORKS else []


def contents_back_sections(
    source: Source, first: int, works: list[WorkGuess], last: int
) -> list[SectionGuess]:
    """Entries of a magazine's contents list that are not stories (e.g. the readers' letters), found
    as a standalone line after the last story."""
    stories = {squash_letters(w.title.split(" (")[0]) for w in works}
    found = []
    for n in range(first, works[0].line):
        match = CONTENTS_ENTRY_RE.match(source.line(n))
        if not match or not is_caps_line(match.group("title")):
            continue
        key = squash_letters(match.group("title"))
        if not key or key in stories:
            continue
        for m in range(works[-1].line + 1, last + 1):
            text = source.line(m).strip()
            if (
                text
                and len(text) < MAX_TITLE_CHARS
                and squash_letters(text) == key
                and isolated(source, m, first)
            ):
                found.append(SectionGuess(m, "other", smart_title(text)))
                break
    return found
