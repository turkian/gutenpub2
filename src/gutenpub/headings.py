"""Heading probes: lines that look like chapter or part headings, and a plain-text contents list.

Every line of the body is classified once (`find_candidates`); the analysis then keeps the
numbered runs that count up (`best_chapter_sequence`) and turns them into heading guesses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import regex

from gutenpub.rules import LIBRARY, Rule, effective_rules, heading_rules, library_rule
from gutenpub.source import Source
from gutenpub.text import is_caps_line, numeral_value, smart_title, squash_letters

CandidateKind = Literal["chapter_word", "part_word", "roman", "number", "rule", "caps"]
# The candidate kind each built-in heading rule gives; a rule added for a book gives `rule`
# (`part_word` at the part level).
LIBRARY_KINDS: dict[str, CandidateKind] = {
    "heading.chapter_word": "chapter_word",
    "heading.part_word": "part_word",
    "heading.roman_alone": "roman",
    "heading.number_alone": "number",
}
CHAPTER_WORD = library_rule("heading.chapter_word") or LIBRARY[0]

CONTENTS_RE = regex.compile(
    r"^\s*(CONTENTS|Contents|TABLE DES MATIÈRES|Table des matières|TABLE|INDEX)\.?\s*$"
)

FRONT_KINDS = {
    "foreword": "foreword",
    "preface": "preface",
    "préface": "preface",
    "avant-propos": "foreword",
    "introduction": "introduction",
    "prologue": "prologue",
    "dedication": "dedication",
    "dédicace": "dedication",
    "author's note": "foreword",
    "note de l'auteur": "foreword",
}
BACK_KINDS = {
    "epilogue": "epilogue",
    "épilogue": "epilogue",
    "afterword": "afterword",
    "postface": "afterword",
    "appendix": "appendix",
    "appendice": "appendix",
    "notes": "notes",
    "glossary": "glossary",
    "glossaire": "glossary",
    "conclusion": "epilogue",
}
MAX_HEADING_CHARS = 80
MAX_CAPS_HEADING_CHARS = 60
MAX_TITLE_LINE_CHARS = 70
TITLE_LOOKAHEAD = 3  # a title on its own line may follow its number after this many lines at most
TOC_WRAP = 2  # lines a contents entry may wrap onto
TOC_MIN_ENTRIES = 3
CONTENTS_LOOKBEHIND = 6  # a "Contents" heading this far above the first entry starts the list
CHAPTER_KINDS: tuple[CandidateKind, ...] = ("chapter_word", "roman", "number", "rule")
NUMBERED_KINDS: tuple[CandidateKind, ...] = ("chapter_word", "part_word", "roman", "number")


@dataclass
class Candidate:
    line: int
    text: str
    kind: CandidateKind
    number: int | None = None
    word: str | None = None  # "Chapter", "Part"... for the *_word kinds
    inline_title: str | None = None
    next_title: str | None = None  # a short standalone line right after (title on its own line)
    next_title_line: int | None = None
    numeral: str | None = None  # the number as written ("XII", "3", "TWELVE")
    rule: str | None = None  # the id of the rule that found it (none for a caps line)
    custom: bool = False  # found by a rule written for this book (an override or an addition)


@dataclass
class TocBlock:
    first: int
    last: int
    entries: list[tuple[int | None, str]]  # (number, title)


@dataclass
class HeadingGuess:
    line: int
    heading_lines: int
    label: str
    title: str | None
    number: int | None
    rule: str | None = None  # the id of the rule that found the heading


@dataclass
class SectionGuess:
    """A front or back matter section: foreword, epilogue, appendix..."""

    line: int
    kind: str
    title: str


# --------------------------------------------------------------------------- line helpers


def paragraph_groups(source: Source, first: int, last: int) -> list[tuple[int, int]]:
    """Blank-line separated groups of lines in [first, last], as (first, last) pairs."""
    groups: list[tuple[int, int]] = []
    start = None
    for n in range(first, last + 1):
        if source.line(n).strip():
            start = n if start is None else start
        elif start is not None:
            groups.append((start, n - 1))
            start = None
    if start is not None:
        groups.append((start, last))
    return groups


def isolated(source: Source, n: int, first: int) -> bool:
    """A line with a blank line (or the body edge) before it."""
    return n == first or not source.line(n - 1).strip()


# --------------------------------------------------------------------------- candidates


def _kind(rule: Rule) -> CandidateKind:
    if rule.level == "part":
        return "part_word"
    return LIBRARY_KINDS.get(rule.id, "rule")


def _from_rule(n: int, text: str, rule: Rule, match: regex.Match[str]) -> Candidate:
    groups = match.groupdict()
    numeral = groups.get("num")
    return Candidate(
        n,
        text,
        _kind(rule),
        number=numeral_value(numeral) if numeral else None,
        word=groups.get("word"),
        inline_title=(groups.get("title") or "").strip(" ._") or None,
        numeral=numeral,
        rule=rule.id,
        custom=rule.custom,
    )


def _classify(source: Source, n: int, first: int, last: int, rules: list[Rule]) -> Candidate | None:
    """The kind of heading line `n` looks like, if any: the first heading rule that matches it."""
    text = source.line(n)
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_HEADING_CHARS:
        return None
    alone = isolated(source, n, first)
    for rule in rules:
        if rule.isolated and not alone:
            continue
        if match := rule.compiled().match(text):
            return _from_rule(n, text, rule, match)
    if (
        alone
        and is_caps_line(stripped)
        and len(stripped) <= MAX_CAPS_HEADING_CHARS
        and (n == last or not source.line(n + 1).strip())
    ):
        return Candidate(n, text, "caps")
    return None


def _title_below(source: Source, candidate: Candidate, last: int, custom: list[Rule]) -> None:
    """Record a short standalone line just below a bare number as its title ("I" then "THE PLANT MEN").
    A line that is itself a heading ("Chapter 2", or a match of the book's own rules) is not a title."""
    n = candidate.line
    nxt = n + 1
    while nxt <= last and nxt <= n + TITLE_LOOKAHEAD and not source.line(nxt).strip():
        nxt += 1
    if nxt > last:
        return
    title = source.line(nxt).strip()
    standalone = nxt == last or not source.line(nxt + 1).strip()
    if (
        standalone
        and 0 < len(title) <= MAX_TITLE_LINE_CHARS
        and not CHAPTER_WORD.compiled().match(source.line(nxt))
        and not any(rule.compiled().match(source.line(nxt)) for rule in custom)
        and (is_caps_line(title) or title.istitle())
    ):
        candidate.next_title, candidate.next_title_line = title, nxt


def find_candidates(
    source: Source, first: int, last: int, rules: list[Rule] | None = None
) -> list[Candidate]:
    """Every heading-like line of [first, last], in order, found by `rules` (default: the library)."""
    tried = heading_rules(rules if rules is not None else effective_rules())
    candidates = []
    for n in range(first, last + 1):
        candidate = _classify(source, n, first, last, tried)
        if candidate is None:
            continue
        if candidate.kind != "caps" and not candidate.inline_title:
            _title_below(source, candidate, last, [rule for rule in tried if rule.custom])
        candidates.append(candidate)
    return candidates


# --------------------------------------------------------------------------- contents list


def _close(source: Source, previous: Candidate, candidate: Candidate) -> bool:
    """Contents entries are close when at most one blank line separates them, after at most
    TOC_WRAP lines that continue the previous entry (a title wrapped onto the next line)."""
    between = source.span(previous.line + 1, candidate.line - 1)
    wrapped = 0
    while wrapped < len(between) and between[wrapped].strip():
        wrapped += 1
    rest = between[wrapped:]
    return wrapped <= TOC_WRAP and len(rest) <= 1 and not any(line.strip() for line in rest)


def _densest_run(source: Source, candidates: list[Candidate]) -> list[Candidate]:
    best: list[Candidate] = []
    run: list[Candidate] = []
    for candidate in candidates:
        if run and not _close(source, run[-1], candidate):
            best = max(best, run, key=len)
            run = []
        run.append(candidate)
    return max(best, run, key=len)


def find_toc(source: Source, candidates: list[Candidate], first: int) -> TocBlock | None:
    """A dense run of numbered heading-like lines (>= 3 close to each other), optionally after 'Contents'."""
    best = _densest_run(source, [c for c in candidates if c.kind in NUMBERED_KINDS])
    if len(best) < TOC_MIN_ENTRIES:
        return None
    start = best[0].line
    for n in range(best[0].line - 1, max(first, best[0].line - CONTENTS_LOOKBEHIND) - 1, -1):
        if CONTENTS_RE.match(source.line(n)):
            start = n
            break
    entries = [(c.number, c.inline_title or "") for c in best]
    return TocBlock(start, best[-1].line, entries)


# --------------------------------------------------------------------------- sequences and guesses


def longest_sequence(candidates: list[Candidate]) -> list[Candidate]:
    """Candidates whose numbers count up by one (restarting at 1 is allowed); others are skipped."""
    chosen: list[Candidate] = []
    expected = None
    for c in candidates:
        if c.number is None:
            continue
        if expected is None or c.number in (expected, 1):
            chosen.append(c)
            expected = c.number + 1
    return chosen


def best_chapter_sequence(candidates: list[Candidate]) -> list[Candidate]:
    """The longest counting run among one kind of chapter heading; [] under two.

    The candidates found by the book's own rules form one more pool, so that headings written in
    two forms (`2. A Title` and `__Chapter 3__`) can count up together. On a tie the book's rules
    win, then "Chapter N"."""
    chapters = [c for c in candidates if c.kind in CHAPTER_KINDS]
    pools: dict[str, list[Candidate]] = {
        kind: [c for c in chapters if c.kind == kind] for kind in CHAPTER_KINDS
    }
    pools["custom"] = [c for c in chapters if c.custom]
    sequences = {name: longest_sequence(pool) for name, pool in pools.items()}
    best = max(sequences, key=lambda name: (len(sequences[name]), name == "custom", name == "chapter_word"))
    return sequences[best] if len(sequences[best]) >= 2 else []


def guess_label(c: Candidate) -> str:
    """'CHAPTER XII.' -> 'Chapter XII'; '_2. A Title._' -> '2'; a bare number or caps line is kept
    as written."""
    if c.word and c.numeral:
        return f"{smart_title(c.word)} {c.numeral}"
    if c.numeral and c.inline_title:
        return c.numeral
    return c.text.strip().rstrip(".")


def heading_from(c: Candidate, toc_titles: dict[int, str]) -> HeadingGuess:
    """A heading guess, its title taken from the line itself, the line below or the contents list."""
    title = c.inline_title
    lines = 1
    if not title and c.next_title:
        title, lines = c.next_title, 2
    toc_title = toc_titles.get(c.number or -1)
    if (
        toc_title
        and (not title or is_caps_line(title))
        and squash_letters(toc_title) == squash_letters(title or toc_title)
    ):
        title = toc_title
    return HeadingGuess(
        c.line, lines, guess_label(c), smart_title(title) if title else None, c.number, c.rule
    )


def chapters_between(
    candidates: list[Candidate], start: int, end: int, toc_titles: dict[int, str]
) -> list[HeadingGuess]:
    """The best numbered chapter sequence among candidates in [start, end)."""
    inside = [c for c in candidates if start <= c.line < end]
    return [heading_from(c, toc_titles) for c in best_chapter_sequence(inside)]
