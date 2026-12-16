"""Project Gutenberg's own text: the credits of its header and its licence (design D16).

`build` shows them on two pages of their own instead of dropping them: the volunteers who
made the text are credited after the cover, and the licence, which asks for its 1.E.1
sentence and the full licence to travel with any copy that carries the Project Gutenberg
name, closes the book. Both are read from the lines outside `body`, so `book.yaml` holds
nothing about them. Their wording is never changed: lines are joined into paragraphs, and
no typography profile is applied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from gutenpub.analyse import END_RE, FIELD_RE, LEGACY_END_RE, START_RE
from gutenpub.config import BookConfig
from gutenpub.source import Source

LICENCE_URL = "https://www.gutenberg.org/license"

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
UPDATED_RE = re.compile(r"\s*Most recently updated:\s*", re.I)
EBOOK_TAG_RE = re.compile(r"\s*\[e[Bb]ook #\d+\]\s*")

# Header fields shown on the credits page, in this order (title and author come from `meta`).
SHOWN_FIELDS = (
    "translator", "editor", "illustrator", "original publication", "release date", "updated", "credits",
)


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


def _header_fields(lines: list[str]) -> dict[str, str]:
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
    release = fields.get("release date", "")
    if release:
        date, *updated = UPDATED_RE.split(release, maxsplit=1)
        fields["release date"] = EBOOK_TAG_RE.sub(" ", date).strip()
        if updated and updated[0].strip():
            fields["updated"] = updated[0].strip()
    return {k: v for k, v in fields.items() if v}


def _licence_blocks(lines: list[str]) -> list[LicenceBlock]:
    blocks = []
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

    matter = GutenbergMatter(fields=_header_fields(header), licence=_licence_blocks(footer))
    notice = next((g for g in _groups(header) if USE_NOTICE_RE.match(g[0])), None)
    if notice:
        matter.use_notice = _join(notice)
    return matter


__all__ = ["LICENCE_URL", "SHOWN_FIELDS", "USE_NOTICE", "GutenbergMatter", "LicenceBlock", "gutenberg_matter"]
