"""Best-practices audit of a built book (design D14).

Two passes, after "EPUB 3 Best Practices" (Garrish & Gylling, O'Reilly 2013) and the
EPUB Accessibility 1.1 discovery metadata:

- `gutenpub.package_audit.audit_package` reads the EPUB files themselves: package
  metadata, navigation, landmarks, content documents and style sheets. What it finds is a
  gutenpub fault, not a book.yaml one (code `package`): it is reported to the user and
  never sent to the LLM.
- `audit_content`, here, reads the cleaned book. A finding it is sure of (Project Gutenberg
  text left in the book, a chapter heading left as a paragraph) is an issue the loop
  fixes in book.yaml. A suspicion (a chapter far longer or shorter than the others, a
  transcriber's note) is a hint for the reviewer, who decides.

Both passes return an `Audit` and report numbers too (pages, words, contents entries) so
the reviewer can judge whether the book is complete.
"""

from __future__ import annotations

import re
import statistics
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

from gutenpub.blocks import Block, BookContent, LineBlock, Paragraph, Section, plain
from gutenpub.issues import GateIssue
from gutenpub.source import Source

WORD = re.compile(r"\w+(?:[’'-]\w+)*")

# Content checks: kept narrow so a correct book never trips them.
GUTENBERG_TEXT = re.compile(
    r"project gutenberg|gutenberg\.org|\*\*\* ?(start|end) of (this|the) project"
    r"|end of (the )?project gutenberg",
    re.IGNORECASE,
)
HEADING_LEFT = re.compile(
    r"^(chapter|chapitre|part|partie|book|livre|section|act|acte|scene|scène)\s+"
    r"([ivxlcdm]+|\d+|[a-zéèêàû-]+)\s*[.:]?$",
    re.IGNORECASE,
)
BARE_NUMERAL = re.compile(r"^([IVXLC]+|\d{1,3})\.?$")
TRANSCRIBER = re.compile(
    r"transcriber[’']?s? note|note du transcripteur|note de transcription", re.IGNORECASE
)
LONG_CHAPTER_FACTOR = 4
LONG_CHAPTER_MIN_WORDS = 15_000
SHORT_CHAPTER_WORDS = 150
INDENTED_SHARE = 0.25  # above this share of indented paragraphs, indentation is the book's normal style
MAX_INDENTED_HINTS = 8
FULL_LINE = 0.85  # a line this share of the wrap width long was wrapped by the transcriber, not broken


@dataclass
class Audit:
    issues: list[GateIssue] = field(default_factory=list)  # package faults and book faults
    hints: list[str] = field(default_factory=list)  # for the reviewer to judge
    stats: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> list[str]:
        """Numbers and hints, one line each, for the reviewer."""
        lines = [f"{key.replace('_', ' ')}: {value}" for key, value in self.stats.items()]
        return lines + [f"hint: {hint}" for hint in self.hints]


def words(text: str) -> int:
    return len(WORD.findall(text))


def element_text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


# --------------------------------------------------------------------------- package


# --------------------------------------------------------------------------- content


def _block_text(block: Block) -> str:
    if isinstance(block, Paragraph):
        return plain(block.text)
    if isinstance(block, LineBlock):
        return " ".join(plain(r) for r in block.rows)
    return ""


def indented_passages(content: BookContent, source: Source) -> list[tuple[int, int, str]]:
    """Runs of body paragraphs indented in the source (a hymn, a song, a letter, a quotation)
    that are printed as ordinary paragraphs: (first line, last line, section path)."""
    found: list[tuple[int, int, str]] = []
    for section in content.sections():
        if section.placement != "body":
            continue
        paragraphs = [b for b in section.blocks if isinstance(b, Paragraph)]
        indented = [
            p
            for p in paragraphs
            if len(p.lines) >= 2 and all(source.line(n).startswith("  ") for n in p.lines)
        ]
        if not indented or len(indented) > INDENTED_SHARE * len(paragraphs):
            continue
        runs: list[list[int]] = []
        for paragraph in indented:
            if runs and paragraph.lines[0] - runs[-1][1] <= 2:
                runs[-1][1] = paragraph.lines[-1]
            else:
                runs.append([paragraph.lines[0], paragraph.lines[-1]])
        found += [(a, b, section.path) for a, b in runs]
    return found


def wrap_width(source: Source) -> int:
    """The width the plain text is wrapped at: the 90th percentile of its non-blank line lengths."""
    lengths = sorted(len(line.rstrip()) for line in source.lines if line.strip())
    return lengths[int(0.9 * (len(lengths) - 1))] if lengths else 0


def wrapped_like_prose(first: int, last: int, source: Source, width: int) -> bool:
    """True when the passage's lines (but each stanza's last) run to the wrap width: the line
    breaks are the transcriber's wrapping, so verse lines run together and `quote` is right."""
    inner = [
        len(source.line(n).rstrip())
        for n in range(first, last)
        if source.line(n).strip() and source.line(n + 1).strip()
    ]
    return bool(inner) and sum(n >= FULL_LINE * width for n in inner) * 2 >= len(inner)


def _indented_hints(content: BookContent, source: Source) -> list[str]:
    """A hint per indented passage printed as ordinary paragraphs, with the block kind that fits it."""
    hints = []
    passages = indented_passages(content, source)
    width = wrap_width(source)
    for first, last, path in passages[:MAX_INDENTED_HINTS]:
        if wrapped_like_prose(first, last, source, width):
            kind = (
                f"its lines run to the wrap width ({width} characters), so its line breaks are the "
                "plain text's wrapping, not the author's: use `quote`, which reflows each stanza "
                "(`verse` would keep the false breaks)"
            )
        else:
            kind = (
                f"its lines stop short of the wrap width ({width} characters), so its line breaks "
                "look real: `verse` or `letter` keep them, `preformatted` also keeps the spacing"
            )
        hints.append(
            f"lines {first}-{last} are indented in the source but printed as ordinary "
            f"paragraphs in {path}: verse, a song, a footnote, a letter, a cipher? A `blocks` "
            f"entry sets it apart; {kind}"
        )
    if len(passages) > MAX_INDENTED_HINTS:
        hints.append(
            f"{len(passages) - MAX_INDENTED_HINTS} more indented passage(s) are printed as "
            "ordinary paragraphs"
        )
    return hints


def _check_block(block: Block, section: Section, audit: Audit) -> None:
    """Project Gutenberg text left in the body (an issue), a heading printed as a paragraph
    (an issue) or a lone numeral (a hint)."""
    text = _block_text(block)
    line = block.lines[0] if block.lines else None
    stripped = text.strip()
    if GUTENBERG_TEXT.search(text) and section.placement == "body":
        audit.issues.append(
            GateIssue(
                "leftover",
                f"Project Gutenberg text is left in {section.path}: “{stripped[:80]}”; "
                "remove it with a removal or move body.start/body.end",
                line=line,
            )
        )
    elif isinstance(block, Paragraph) and HEADING_LEFT.match(stripped):
        audit.issues.append(
            GateIssue(
                "leftover",
                f"“{stripped}” is printed as a paragraph in {section.path}: it looks like a "
                "heading the structure missed",
                line=line,
            )
        )
    elif isinstance(block, Paragraph) and BARE_NUMERAL.match(stripped):
        audit.hints.append(
            f"line {line}: “{stripped}” stands alone in {section.path}; "
            "a missed heading, or a numbered section the book really has?"
        )


def _chapter_length_hints(chapters: list[tuple[int, str, int | None]], audit: Audit) -> None:
    """Chapters far longer or shorter than the others, and the chapter numbers for the reviewer."""
    if len(chapters) < 3:
        return
    median = statistics.median(n for n, _, _ in chapters)
    for count, path, line in chapters:
        if count >= LONG_CHAPTER_MIN_WORDS and count > LONG_CHAPTER_FACTOR * median:
            audit.hints.append(
                f"line {line}: {path} has {count} words, {count / median:.0f}× the median "
                "chapter; a heading inside it may have been missed"
            )
        elif count < SHORT_CHAPTER_WORDS:
            audit.hints.append(f"line {line}: {path} has only {count} words; is it a real chapter?")
    audit.stats = {
        "chapters": len(chapters),
        "median_chapter_words": int(median),
        "shortest_chapter_words": min(n for n, _, _ in chapters),
        "longest_chapter_words": max(n for n, _, _ in chapters),
    }


def audit_content(content: BookContent, source: Source | None = None) -> Audit:
    """Faults in the cleaned book that book.yaml can fix, and hints for the reviewer."""
    audit = Audit()
    if source is not None:
        audit.hints += _indented_hints(content, source)
    chapters: list[tuple[int, str, int | None]] = []  # (words, path, line)
    seen_transcriber = False
    for section in content.sections():
        section_words = 0
        for block in section.blocks:
            text = _block_text(block)
            section_words += words(text)
            _check_block(block, section, audit)
            if not seen_transcriber and TRANSCRIBER.search(text):
                seen_transcriber = True
                line = block.lines[0] if block.lines else None
                audit.hints.append(
                    f"line {line}: a transcriber's note is kept in {section.path}; keep it only "
                    "if it helps the reader (it is not part of the original book)"
                )
        if section.level == "chapter":
            chapters.append((section_words, section.path, section.line))
    _chapter_length_hints(chapters, audit)
    return audit
