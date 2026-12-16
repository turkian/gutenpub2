"""Heuristic analysis of a Gutenberg text (no LLM): header facts, probes, and a draft structure.

The probes produce *candidates* (heading lines, a plain-text table of contents, opening
material, verse-like blocks); `draft_config` turns them into a first book.yaml. The LLM
loop (init) and the user refine that draft. When in doubt, text is kept and flagged.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any

import regex

from gutenpub.anthology import WorkGuess, contents_back_sections, find_works
from gutenpub.config import BookConfig, parse_config
from gutenpub.gutenberg import Header, parse_header
from gutenpub.headings import (
    BACK_KINDS,
    FRONT_KINDS,
    Candidate,
    HeadingGuess,
    SectionGuess,
    TocBlock,
    best_chapter_sequence,
    chapters_between,
    find_candidates,
    find_toc,
    heading_from,
    longest_sequence,
)
from gutenpub.passages import (
    OPENING_WINDOW,
    TOC_REASON,
    Drop,
    boxed_notes,
    find_verse,
    merge_drops,
    opening_drops,
)
from gutenpub.rules import RULES_VERSION, Rule, RuleSpan, effective_rules, recorded, rule_spans, unclaimed
from gutenpub.source import Source
from gutenpub.text import smart_title

ITALICS_RE = regex.compile(r"(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])", regex.DOTALL)
BARE_ILLUSTRATION_RE = regex.compile(r"(?m)^\s*\[Illustration\]\s*$", regex.IGNORECASE)
CAPTIONED_ILLUSTRATION_RE = regex.compile(r"\[Illustration(?::|\]\s*\S)", regex.IGNORECASE)
DEFAULT_WIDTH = 70
MAX_FACT_CANDIDATES = 400


@dataclass
class Analysis:
    header: Header
    source: Source
    median_width: int
    wide_width: int
    candidates: list[Candidate]
    toc: TocBlock | None
    chapters: list[HeadingGuess]
    parts: list[tuple[HeadingGuess, list[HeadingGuess]]]
    front: list[SectionGuess]
    back: list[SectionGuess]
    drops: list[Drop]
    verse: list[tuple[int, int]]
    quote_style: dict[str, int]
    italics: int
    illustrations: dict[str, int]
    notes: list[str]
    works: list[WorkGuess] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=effective_rules)  # the effective rule set it ran
    rule_drops: list[RuleSpan] = field(default_factory=list)  # runs of lines drop rules matched
    rule_blocks: list[RuleSpan] = field(default_factory=list)  # runs of lines block rules matched

    @property
    def body(self) -> tuple[int, int]:
        return self.header.body_start, self.header.body_end

    def facts(self) -> dict[str, Any]:
        """A compact, JSON-friendly summary for the LLM plan step and reports."""
        return {
            "header": {
                "title": self.header.title,
                "author": self.header.author,
                "language": self.header.language,
                "ebook_id": self.header.ebook_id,
                "release_date": self.header.release_date,
                "illustrator": self.header.illustrator,
                "warnings": self.header.warnings,
            },
            "body": {"start": self.body[0], "end": self.body[1]},
            "line_width": {"median": self.median_width, "p90": self.wide_width},
            "toc": None
            if not self.toc
            else {"lines": [self.toc.first, self.toc.last], "entries": len(self.toc.entries)},
            "heading_candidates": [
                {
                    "line": c.line,
                    "text": c.text.strip()[:80],
                    "kind": c.kind,
                    "number": c.number,
                    "title_line": c.next_title_line,
                }
                for c in self.candidates[:MAX_FACT_CANDIDATES]
            ],
            "chapters_found": len(self.chapters)
            + sum(len(c) for _, c in self.parts)
            + sum(len(w.chapters) for w in self.works),
            "works": [
                {
                    "line": w.line,
                    "heading_lines": w.heading_lines,
                    "title": w.title,
                    "author": w.author,
                    "chapters": len(w.chapters),
                }
                for w in self.works
            ],
            "parts_found": len(self.parts),
            "front": [vars(s) for s in self.front],
            "back": [vars(s) for s in self.back],
            "drafted_drops": [{"lines": [a, b], "reason": r} for a, b, r in self.drops],
            "verse_candidates": [list(v) for v in self.verse],
            "quote_style": self.quote_style,
            "italics_pairs": self.italics,
            "illustrations": self.illustrations,
            "notes": self.notes,
        }


# --------------------------------------------------------------------------- analysis steps


@dataclass
class _Headings:
    """The chosen chapter and part headings, and the span of the main text they cover."""

    chapters: list[HeadingGuess]
    parts: list[tuple[HeadingGuess, list[HeadingGuess]]]
    heading_lines: set[int]  # lines of the chosen chapter and part candidates
    first_main: int | None
    last_main: int | None

    @property
    def main(self) -> list[HeadingGuess]:
        return [ch for _, chs in self.parts for ch in chs] or self.chapters


def _line_widths(source: Source, first: int, last: int) -> tuple[int, int]:
    """The median and 90th-percentile width of the body's non-blank lines."""
    widths = sorted(len(line) for line in source.span(first, last) if line.strip())
    if not widths:
        return DEFAULT_WIDTH, DEFAULT_WIDTH
    return int(statistics.median(widths)), widths[int(len(widths) * 0.9)]


def _works_with_chapters(
    source: Source, candidates: list[Candidate], first: int, last: int
) -> list[WorkGuess]:
    works = find_works(source, first, last)
    for i, work in enumerate(works):  # chapter numbers restart in each story
        end = works[i + 1].line if i + 1 < len(works) else last + 1
        work.chapters = chapters_between(candidates, work.line + work.heading_lines, end, {})
    return works


def _parts_of(
    part_cands: list[Candidate], chapters: list[HeadingGuess], last: int, notes: list[str]
) -> list[tuple[HeadingGuess, list[HeadingGuess]]]:
    """Parts with their chapters; none when chapters come before the first part."""
    if not part_cands or not chapters:
        return []
    chapters_before = [ch for ch in chapters if ch.line < part_cands[0].line]
    if chapters_before:
        notes.append(
            f"{len(chapters_before)} chapter(s) before the first part were left out of the parts; review"
        )
        return []
    parts = []
    for i, p in enumerate(part_cands):
        end = part_cands[i + 1].line if i + 1 < len(part_cands) else last + 1
        parts.append((heading_from(p, {}), [ch for ch in chapters if p.line < ch.line < end]))
    return parts


def _choose_headings(
    candidates: list[Candidate],
    works: list[WorkGuess],
    toc_titles: dict[int, str],
    last: int,
    notes: list[str],
) -> _Headings:
    if works:  # an anthology: chapters belong to the stories
        story_lines = {ch.line for w in works for ch in w.chapters}
        chapter_cands = [c for c in candidates if c.line in story_lines]
        return _Headings(
            chapters=[],
            parts=[],
            heading_lines={c.line for c in chapter_cands},
            first_main=works[0].line,
            last_main=works[-1].line,
        )
    chapter_cands = best_chapter_sequence(candidates)
    part_cands = longest_sequence([c for c in candidates if c.kind == "part_word"])
    if len(part_cands) < 2:
        part_cands = []
    chapters = [heading_from(c, toc_titles) for c in chapter_cands]
    parts = _parts_of(part_cands, chapters, last, notes)
    main = [ch for _, chs in parts for ch in chs] or chapters
    first_main = (parts[0][0].line if parts else main[0].line) if main else None
    return _Headings(
        chapters=chapters,
        parts=parts,
        heading_lines={c.line for c in chapter_cands} | {c.line for c in part_cands},
        first_main=first_main,
        last_main=main[-1].line if main else None,
    )


def _matter_sections(
    candidates: list[Candidate], headings: _Headings
) -> tuple[list[SectionGuess], list[SectionGuess]]:
    """Front and back matter: a capitals line such as PREFACE before the chapters, EPILOGUE after."""
    front: list[SectionGuess] = []
    back: list[SectionGuess] = []
    title_lines = {h.line + 1 for h in headings.main}
    for c in candidates:
        if c.kind != "caps" or c.line in headings.heading_lines or c.line in title_lines:
            continue
        text = c.text.strip().strip(".")
        key = text.lower()
        if headings.first_main and c.line < headings.first_main and key in FRONT_KINDS:
            front.append(SectionGuess(c.line, FRONT_KINDS[key], smart_title(text)))
        elif headings.last_main and c.line > headings.last_main and key in BACK_KINDS:
            back.append(SectionGuess(c.line, BACK_KINDS[key], smart_title(text)))
    return front, back


def _find_drops(
    source: Source,
    header: Header,
    toc: TocBlock | None,
    first_node: int | None,
    notes: list[str],
) -> list[Drop]:
    first, last = header.body_start, header.body_end
    # Only the opening is searched for repeated titles and credits: never a whole story.
    opening_end = min((first_node - 1) if first_node else last, first + OPENING_WINDOW)
    drops, opening_notes = opening_drops(source, header, toc, first, opening_end)
    if first_node:
        notes += opening_notes
    drops += boxed_notes(source, first, last)
    if toc and toc.first <= opening_end and (first_node is None or toc.last < first_node):
        # A contents list that starts in the opening is dropped whole, even past the window.
        drops.append((toc.first, toc.last, TOC_REASON))
    drops = merge_drops(drops, source)
    if toc and not any(a <= toc.first and toc.last <= b for a, b, _ in drops):
        notes.append(f"a table of contents was found at lines {toc.first}-{toc.last} but not dropped; review")
    return drops


def _text_style(body_text: str) -> tuple[dict[str, int], int, dict[str, int]]:
    """Quote marks, `_italics_` pairs and illustration markers, counted."""
    quote_style = {
        "straight_double": body_text.count('"'),
        "curly_double": body_text.count("“") + body_text.count("”"),
        "guillemets": body_text.count("«"),
        "straight_single": body_text.count("'"),
    }
    illustrations = {
        "bare": len(BARE_ILLUSTRATION_RE.findall(body_text)),
        "with_caption": len(CAPTIONED_ILLUSTRATION_RE.findall(body_text)),
    }
    return quote_style, len(ITALICS_RE.findall(body_text)), illustrations


def analyse(source: Source, book_rules: list[Rule] | None = None) -> Analysis:
    """Run every probe on the source and gather the facts a first book.yaml is drafted from.

    `book_rules`: the rules recorded in the book's book.yaml, merged with the library's."""
    header = parse_header(source)
    first, last = header.body_start, header.body_end
    median, wide = _line_widths(source, first, last)
    notes = list(header.warnings)
    rules = effective_rules(book_rules or [])

    candidates = find_candidates(source, first, last, rules)
    toc = find_toc(source, candidates, first)
    toc_lines = set(range(toc.first, toc.last + 1)) if toc else set()
    body_cands = [c for c in candidates if c.line not in toc_lines]
    toc_titles = {num: title for num, title in (toc.entries if toc else []) if num and title}

    works = _works_with_chapters(source, body_cands, first, last)
    headings = _choose_headings(body_cands, works, toc_titles, last, notes)
    front, back = _matter_sections(body_cands, headings)
    if works:
        known = {s.line for s in back}
        back += [s for s in contents_back_sections(source, first, works, last) if s.line not in known]
        back.sort(key=lambda s: s.line)
        notes.append(f"anthology: {len(works)} stories found from their bylines; review titles and authors")

    first_main = headings.first_main
    first_node = min([s.line for s in front] + ([first_main] if first_main else []), default=None)
    # A rule written for the book wins over the heuristics where both claim a line.
    rule_drops = rule_spans(rules, source, first, last, "drop")
    rule_blocks = rule_spans(rules, source, first, last, "block")
    claimed = [*rule_drops, *rule_blocks]
    drops = unclaimed(_find_drops(source, header, toc, first_node, notes), claimed)
    dropped = {n for a, b, _ in drops for n in range(a, b + 1)}
    dropped |= {n for s in rule_drops for n in range(s.first, s.last + 1)}
    verse = unclaimed(
        [
            v
            for v in find_verse(source, first, last, median, dropped)
            if not any(n in dropped for n in range(*v))
        ],
        claimed,
    )
    quote_style, italics, illustrations = _text_style("\n".join(source.span(first, last)))

    main = headings.main
    if not main and not works:
        notes.append("no chapter headings found: the whole body becomes one untitled text")
    if toc and main and len(toc.entries) != len(main):
        notes.append(
            f"the table of contents lists {len(toc.entries)} entries, {len(main)} chapters were found"
        )
    return Analysis(
        header=header,
        source=source,
        median_width=median,
        wide_width=wide,
        candidates=candidates,
        toc=toc,
        chapters=headings.chapters if not headings.parts else [],
        parts=headings.parts,
        front=front,
        back=back,
        drops=drops,
        verse=verse,
        quote_style=quote_style,
        italics=italics,
        illustrations=illustrations,
        notes=notes,
        works=works,
        rules=rules,
        rule_drops=rule_drops,
        rule_blocks=rule_blocks,
    )


# --------------------------------------------------------------------------- draft config


def _node_data(h: HeadingGuess) -> dict[str, Any]:
    data: dict[str, Any] = {"line": h.line, "label": h.label}
    if h.heading_lines != 1:
        data["heading_lines"] = h.heading_lines
    if h.title:
        data["title"] = h.title
    if h.rule:
        data["rule"] = h.rule
    return data


def _structure_data(analysis: Analysis) -> dict[str, Any]:
    structure: dict[str, Any] = {}
    if analysis.front:
        structure["front"] = [{"line": s.line, "kind": s.kind, "title": s.title} for s in analysis.front]
    if analysis.works:
        structure["works"] = [
            {
                "line": w.line,
                "heading_lines": w.heading_lines,
                "title": w.title,
                "author": w.author,
                **({"chapters": [_node_data(c) for c in w.chapters]} if w.chapters else {}),
            }
            for w in analysis.works
        ]
    elif analysis.parts:
        structure["parts"] = [
            {**_node_data(p), "chapters": [_node_data(c) for c in chs]} for p, chs in analysis.parts
        ]
    elif analysis.chapters:
        structure["chapters"] = [_node_data(c) for c in analysis.chapters]
    if analysis.back:
        structure["back"] = [{"line": s.line, "kind": s.kind, "title": s.title} for s in analysis.back]
    return structure


def draft_config(
    analysis: Analysis, source_file: str = "book.txt", rules_version: int = RULES_VERSION
) -> BookConfig:
    """The first book.yaml, validated against the schema, with the rule set it was found by.

    `rules_version`: the library version the rules come from (an older one for rules recorded
    in a previous book.yaml)."""
    header = analysis.header
    meta: dict[str, Any] = {
        "title": header.title or "Untitled",
        "author": header.author or "Anonymous",
        "language": header.language,
    }
    if header.ebook_id:
        meta["gutenberg_id"] = header.ebook_id
    if header.release_date:
        meta["release_date"] = header.release_date
    if header.illustrator:
        meta["illustrator"] = header.illustrator

    blocks: list[tuple[tuple[int, int], dict[str, Any]]] = [
        ((a, b), {"lines": [a, b], "kind": "verse"}) for a, b in analysis.verse
    ]
    blocks += [
        ((s.first, s.last), {"lines": [s.first, s.last], "kind": s.rule.block, "rule": s.rule.id})
        for s in analysis.rule_blocks
    ]
    data = {
        "source": {"file": source_file, "sha256": analysis.source.sha256},
        "meta": meta,
        "body": {"start": header.body_start, "end": header.body_end},
        "structure": _structure_data(analysis),
        "drop": [{"lines": [a, b], "reason": reason} for a, b, reason in analysis.drops]
        + [
            {"lines": [s.first, s.last], "reason": s.rule.reason or s.rule.id, "rule": s.rule.id}
            for s in analysis.rule_drops
        ],
        "blocks": [data for _, data in sorted(blocks, key=lambda item: item[0])],
        "rules": {
            "version": rules_version,
            "items": recorded(analysis.rules, analysis.source, header.body_start, header.body_end),
        },
    }
    return parse_config(data)
