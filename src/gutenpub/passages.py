"""Passage probes of the heuristic analysis: opening material to drop, boxed notes, verse.

Each probe returns line ranges (1-based, inclusive) with a reason, for `gutenpub.analyse`
to put in the draft book.yaml. When in doubt, text is kept.
"""

from __future__ import annotations

import statistics

import regex

from gutenpub.gutenberg import Header
from gutenpub.headings import CONTENTS_RE, TocBlock, paragraph_groups
from gutenpub.source import Source
from gutenpub.text import squash_letters

CREDIT_HINTS = (
    "produced by",
    "this etext was produced",
    "this ebook was produced",
    "transcriber",
    "editorial note",
    "note de l'éditeur",
    "note du transcripteur",
    "we thank",
    "nous remercions",
    "proofreading team",
    "distributed proofreading",
    "pgdp.net",
    "gallica.bnf.fr",
)


TOC_REASON = "plain-text table of contents"


Drop = tuple[int, int, str]  # first line, last line, reason


BOX_EDGE_RE = regex.compile(r"^\s*\+-{5,}\+\s*$")


ILLUSTRATION_RE = regex.compile(r"^\s*\[Illustration", regex.IGNORECASE)


OPENING_WINDOW = 150


MAX_KEPT_NOTES = 5


MAX_BOX_LINES = 80


VERSE_WIDTH_SHARE = 0.75  # verse lines are shorter than this share of the median line


VERSE_MIN_SPREAD = 3  # ...and their lengths vary by more than this (standard deviation)


def opening_drops(
    source: Source, header: Header, toc: TocBlock | None, first: int, last: int
) -> tuple[list[Drop], list[str]]:
    """Classify paragraph groups of the opening: repeated title, author line, TOC, credits."""
    drops: list[Drop] = []
    notes: list[str] = []
    kept: list[str] = []
    title_key = squash_letters(header.title or "")
    author_key = squash_letters(header.author or "")
    for a, b in paragraph_groups(source, first, last):
        text = " ".join(source.line(n).strip() for n in range(a, b + 1))
        key = squash_letters(text)
        lower = text.lower()
        reason = None
        if (toc and a >= toc.first and b <= toc.last) or CONTENTS_RE.match(text):
            reason = TOC_REASON
        elif ILLUSTRATION_RE.match(text) and text.strip().lower() == "[illustration]":
            continue  # cleanup removes bare markers on its own
        elif title_key and key and (key == title_key or (len(key) >= 6 and key in title_key)):
            reason = "title repeated from the title page"
        elif author_key and key in (author_key, "by" + author_key, "par" + author_key):
            reason = "author line repeated from the title page"
        elif any(hint in lower[:60] for hint in CREDIT_HINTS) or BOX_EDGE_RE.match(source.line(a)):
            reason = "production credits and transcriber's notes"
        if reason:
            drops.append((a, b, reason))
        else:
            kept.append(f"lines {a}-{b}: {text[:50]!r}")
    if kept:
        more = f" and {len(kept) - MAX_KEPT_NOTES} more" if len(kept) > MAX_KEPT_NOTES else ""
        notes.append("kept before the first heading (review): " + "; ".join(kept[:MAX_KEPT_NOTES]) + more)
    return drops, notes


def boxed_notes(source: Source, first: int, last: int) -> list[Drop]:
    """+-----+ boxes containing a transcriber's note, anywhere in the body."""
    drops: list[Drop] = []
    n = first
    while n <= last:
        if BOX_EDGE_RE.match(source.line(n)):
            end = next(
                (
                    k
                    for k in range(n + 1, min(last, n + MAX_BOX_LINES) + 1)
                    if BOX_EDGE_RE.match(source.line(k))
                ),
                None,
            )
            if end and "transcriber" in " ".join(source.span(n, end)).lower():
                drops.append((n, end, "transcriber's note"))
                n = end + 1
                continue
        n += 1
    return drops


def merge_drops(drops: list[Drop], source: Source) -> list[Drop]:
    """Merge drops with the same reason separated only by blank lines."""
    merged: list[Drop] = []
    for a, b, reason in sorted(drops):
        if merged:
            pa, pb, pr = merged[-1]
            gap_blank = all(not source.line(k).strip() for k in range(pb + 1, a))
            if pr == reason and gap_blank:
                merged[-1] = (pa, max(pb, b), reason)
                continue
            if a <= pb:
                continue
        merged.append((a, b, reason))
    return merged


def find_verse(source: Source, first: int, last: int, median: int, skip: set[int]) -> list[tuple[int, int]]:
    """Runs of >= 3 short, indented lines of varying length: probably verse."""
    blocks = []
    for a, b in paragraph_groups(source, first, last):
        if b - a < 2 or a in skip:
            continue
        rows = source.span(a, b)
        if (
            all(r.startswith("  ") for r in rows)
            and max(len(r.strip()) for r in rows) < VERSE_WIDTH_SHARE * median
        ):
            lengths = [len(r.strip()) for r in rows]
            if statistics.pstdev(lengths) > VERSE_MIN_SPREAD:
                blocks.append((a, b))
    return blocks
