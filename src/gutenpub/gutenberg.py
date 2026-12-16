"""Project Gutenberg's file format: its markers, its header and its licence (design D16).

`parse_header` reads the facts `init` drafts book.yaml from (title, author, language, where
the body starts and ends). `gutenberg_matter` reads what `build` shows on two pages of their
own instead of dropping it: the volunteers who made the text are credited after the cover,
and the licence, which asks for its 1.E.1 sentence and the full licence to travel with any
copy that carries the Project Gutenberg name, closes the book. Both are read from the lines
outside `body`, so `book.yaml` holds nothing about them. Their wording is never changed:
lines are joined into paragraphs, and no typography profile is applied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gutenpub.config import BookConfig
    from gutenpub.source import Source

SITE_URL = "https://www.gutenberg.org/"
LICENCE_URL = f"{SITE_URL}license"


def ebook_url(gutenberg_id: int) -> str:
    """The book's page on the Project Gutenberg site."""
    return f"{SITE_URL}ebooks/{gutenberg_id}"


START_RE = re.compile(r"^\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK", re.IGNORECASE)
END_RE = re.compile(r"^\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK", re.IGNORECASE)
LEGACY_END_RE = re.compile(r"^\s*End of (?:the )?Project Gutenberg", re.IGNORECASE)
FIELD_RE = re.compile(
    r"^(Title|Author|Editor|Illustrator|Translator|Release [Dd]ate|Language|Credits"
    r"|Original publication):\s*(.*)$"
)
EBOOK_RE = re.compile(r"\[e[Bb]ook #(\d+)\]")
HEADER_SEARCH_LINES = 120  # without a START marker, header fields are looked for this far

LANGUAGES = {
    "english": "en",
    "french": "fr",
    "german": "de",
    "spanish": "es",
    "italian": "it",
    "portuguese": "pt",
    "dutch": "nl",
    "latin": "la",
    "finnish": "fi",
    "swedish": "sv",
    "danish": "da",
    "norwegian": "no",
    "polish": "pl",
    "russian": "ru",
    "greek": "el",
    "esperanto": "eo",
    "catalan": "ca",
    "hungarian": "hu",
}

# Paragraph 1.E.1 of the licence: the sentence that must appear with every copy. Used when
# the header does not give it (older files); the header's own wording is preferred.
USE_NOTICE = (
    "This eBook is for the use of anyone anywhere in the United States and most other parts of "
    "the world at no cost and with almost no restrictions whatsoever. You may copy it, give it "
    "away or re-use it under the terms of the Project Gutenberg License included with this eBook "
    "or online at www.gutenberg.org. If you are not located in the United States, you will have "
    "to check the laws of the country where you are located before using this eBook."
)
USE_NOTICE_RE = re.compile(r"^\s*This e[Bb]ook is for the use of anyone anywhere")
SECTION_RE = re.compile(r"^Section \d+\.\s")  # "Section 1. General Terms of Use…"
UPDATED_RE = re.compile(r"\s*Most recently updated:\s*", re.IGNORECASE)
EBOOK_TAG_RE = re.compile(r"\s*\[e[Bb]ook #\d+\]\s*")

# Header fields shown on the credits page, in this order (title and author come from `meta`).
SHOWN_FIELDS = (
    "translator",
    "editor",
    "illustrator",
    "original publication",
    "release date",
    "updated",
    "credits",
)


# --------------------------------------------------------------------------- header fields


def header_fields(lines: list[str] | tuple[str, ...]) -> dict[str, str]:
    """`Field: value` lines of the header (lower-case field -> value); indented lines continue a value."""
    fields: dict[str, str] = {}
    current = None
    for line in lines:
        match = FIELD_RE.match(line)
        if match:
            current = match.group(1).lower()
            fields[current] = match.group(2).strip()
        elif current and line.startswith((" ", "\t")) and line.strip():
            fields[current] += " " + line.strip()
        else:
            current = None
    return fields


@dataclass
class Header:
    title: str | None = None
    author: str | None = None
    language: str = "en"
    release_date: str | None = None
    ebook_id: int | None = None
    illustrator: str | None = None
    editor: str | None = None
    start_marker: int | None = None
    end_marker: int | None = None
    body_start: int = 1
    body_end: int = 1
    warnings: list[str] = field(default_factory=list)


def _find_markers(source: Source, header: Header) -> None:
    for number, line in enumerate(source.lines, 1):
        if header.start_marker is None and START_RE.match(line):
            header.start_marker = number
        elif END_RE.match(line):
            header.end_marker = number
            break


def _read_fields(fields: dict[str, str], header: Header) -> None:
    header.title = fields.get("title") or None
    header.author = fields.get("author") or None
    header.illustrator = fields.get("illustrator") or None
    header.editor = fields.get("editor") or None
    release = fields.get("release date", "")
    if release:
        ebook = EBOOK_RE.search(release)
        header.ebook_id = int(ebook.group(1)) if ebook else None
        header.release_date = EBOOK_RE.sub("", release).split(" Most recently")[0].strip() or None
    language = fields.get("language", "").split(",")[0].strip().lower()
    header.language = LANGUAGES.get(language, "en")
    if language and language not in LANGUAGES:
        header.warnings.append(f"unknown language {language!r}; assuming en")


def _body_bounds(source: Source, header: Header, limit: int) -> None:
    """Body start and end from the markers, guessed when one is missing, then trimmed of blank lines."""
    if header.start_marker is None:
        header.warnings.append(
            "START marker missing: body start guessed after the header fields; review body.start"
        )
        last_field = max(
            (i for i, line in enumerate(source.lines[:limit], 1) if FIELD_RE.match(line)), default=0
        )
        header.body_start = min(last_field + 1, source.line_count)
    else:
        header.body_start = header.start_marker + 1
    if header.end_marker is None:
        legacy = next(
            (
                i
                for i, line in enumerate(source.lines, 1)
                if i > header.body_start and LEGACY_END_RE.match(line)
            ),
            None,
        )
        header.warnings.append("END marker missing: body end guessed; review body.end")
        header.body_end = (legacy - 1) if legacy else source.line_count
    else:
        header.body_end = header.end_marker - 1
    while header.body_start < header.body_end and not source.line(header.body_start).strip():
        header.body_start += 1
    while header.body_end > header.body_start and not source.line(header.body_end).strip():
        header.body_end -= 1


def parse_header(source: Source) -> Header:
    """The header's facts and the body's bounds, with a warning for each guess."""
    header = Header()
    _find_markers(source, header)
    limit = header.start_marker or min(source.line_count, HEADER_SEARCH_LINES)
    _read_fields(header_fields(source.lines[:limit]), header)
    _body_bounds(source, header, limit)
    return header


# --------------------------------------------------------------------------- credits and licence


@dataclass
class LicenceBlock:
    kind: str  # "heading", "paragraph" or "quote" (an indented passage, such as the 1.E.1 sentence)
    # A heading's text may hold several lines, separated by "\n".
    text: str


@dataclass
class GutenbergMatter:
    fields: dict[str, str] = field(default_factory=dict)  # lower-case header field -> value
    use_notice: str = USE_NOTICE
    licence: list[LicenceBlock] = field(default_factory=list)


def _groups(lines: list[str]) -> list[list[str]]:
    """Blank-line separated groups of lines."""
    groups: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            groups[-1].append(line)
        elif groups[-1]:
            groups.append([])
    return [g for g in groups if g]


def _join(group: list[str]) -> str:
    return " ".join(" ".join(line.split()) for line in group)


def _credit_fields(lines: list[str]) -> dict[str, str]:
    """Header fields for the credits page, the release date split from its last update."""
    fields = header_fields(lines)
    release = fields.get("release date", "")
    if release:
        date, *updated = UPDATED_RE.split(release, maxsplit=1)
        fields["release date"] = EBOOK_TAG_RE.sub(" ", date).strip()
        if updated and updated[0].strip():
            fields["updated"] = updated[0].strip()
    return {k: v for k, v in fields.items() if v}


def _licence_blocks(lines: list[str]) -> list[LicenceBlock]:
    blocks: list[LicenceBlock] = []
    for group in _groups(lines):
        text = _join(group)
        letters = [c for c in text if c.isalpha()]
        if SECTION_RE.match(text):
            blocks.append(LicenceBlock("heading", text))
        elif len(group) == 1 and letters and all(c.isupper() for c in letters):
            if blocks and blocks[-1].kind == "heading":  # a run of headings is one heading, line by line
                blocks[-1].text += "\n" + text
            else:
                blocks.append(LicenceBlock("heading", text))
        elif all(line.startswith((" ", "\t")) for line in group):
            blocks.append(LicenceBlock("quote", text))
        else:
            blocks.append(LicenceBlock("paragraph", text))
    return blocks


def gutenberg_matter(config: BookConfig, source: Source) -> GutenbergMatter | None:
    """The header credits and the licence of a Project Gutenberg source; None for another source."""
    start, end = config.body.start, min(config.body.end, source.line_count)
    header = [line for line in source.lines[: start - 1] if not START_RE.match(line)]
    footer = list(source.lines[end:])
    while footer and not footer[0].strip():
        footer.pop(0)
    if footer and (END_RE.match(footer[0]) or LEGACY_END_RE.match(footer[0])):
        footer.pop(0)
    if not any("project gutenberg" in line.lower() for line in header + footer):
        return None

    matter = GutenbergMatter(fields=_credit_fields(header), licence=_licence_blocks(footer))
    notice = next((g for g in _groups(header) if USE_NOTICE_RE.match(g[0])), None)
    if notice:
        matter.use_notice = _join(notice)
    return matter
