"""Heuristic analysis of a Gutenberg text (no LLM): header facts, probes, and a draft structure.

The probes produce *candidates* (heading lines, a plain-text table of contents, opening
material, verse-like blocks); `draft_config` turns them into a first book.yaml. The LLM
loop (init) and the user refine that draft. When in doubt, text is kept and flagged.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass, field

import regex

from gutenpub.config import BookConfig, parse_config
from gutenpub.source import Source

LANGUAGES = {
    "english": "en", "french": "fr", "german": "de", "spanish": "es", "italian": "it", "portuguese": "pt",
    "dutch": "nl", "latin": "la", "finnish": "fi", "swedish": "sv", "danish": "da", "norwegian": "no",
    "polish": "pl", "russian": "ru", "greek": "el", "esperanto": "eo", "catalan": "ca", "hungarian": "hu",
}

START_RE = re.compile(r"^\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK", re.I)
END_RE = re.compile(r"^\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK", re.I)
LEGACY_END_RE = re.compile(r"^\s*End of (?:the )?Project Gutenberg", re.I)
FIELD_RE = re.compile(
    r"^(Title|Author|Editor|Illustrator|Translator|Release [Dd]ate|Language|Credits|Original publication):\s*(.*)$"
)
EBOOK_RE = re.compile(r"\[e[Bb]ook #(\d+)\]")

ROMAN = r"[IVXLCDM]+"
NUMBER_WORDS = {
    w: i
    for i, w in enumerate(
        "ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN FIFTEEN SIXTEEN "
        "SEVENTEEN EIGHTEEN NINETEEN TWENTY".split(),
        1,
    )
}
NUMERAL = rf"(?P<num>{ROMAN}|\d{{1,3}}|{'|'.join(NUMBER_WORDS)})"
CHAPTER_WORD_RE = regex.compile(
    rf"^\s*(?P<word>CHAPTER|Chapter|CHAPITRE|Chapitre|STAVE|Stave|LETTER|Letter|LETTRE|Lettre)\s+{NUMERAL}"
    r"(?P<rest>[.:\-—–]?\s*(?P<title>.*?))\s*$"
)
PART_WORD_RE = regex.compile(
    rf"^\s*(?P<word>PART|Part|BOOK|Book|PARTIE|Partie|LIVRE|Livre|TOME|Tome|VOLUME|Volume)\s+{NUMERAL}"
    r"(?P<rest>[.:\-—–]?\s*(?P<title>.*?))\s*$"
)
ROMAN_ALONE_RE = regex.compile(rf"^\s*(?P<num>{ROMAN})\.?\s*$")
NUMBER_ALONE_RE = regex.compile(r"^\s*(?P<num>\d{1,3})\.?\s*$")
CONTENTS_RE = regex.compile(r"^\s*(CONTENTS|Contents|TABLE DES MATIÈRES|Table des matières|TABLE|INDEX)\.?\s*$")
BOX_EDGE_RE = regex.compile(r"^\s*\+-{5,}\+\s*$")
ILLUSTRATION_RE = regex.compile(r"^\s*\[Illustration", regex.I)

FRONT_KINDS = {
    "foreword": "foreword", "preface": "preface", "préface": "preface", "avant-propos": "foreword",
    "introduction": "introduction", "prologue": "prologue", "dedication": "dedication",
    "dédicace": "dedication", "author's note": "foreword", "note de l'auteur": "foreword",
}
BACK_KINDS = {
    "epilogue": "epilogue", "épilogue": "epilogue", "afterword": "afterword", "postface": "afterword",
    "appendix": "appendix", "appendice": "appendix", "notes": "notes", "glossary": "glossary",
    "glossaire": "glossary", "conclusion": "epilogue",
}
CREDIT_HINTS = (
    "produced by", "this etext was produced", "this ebook was produced", "transcriber", "editorial note",
    "note de l'éditeur", "note du transcripteur", "we thank", "nous remercions", "proofreading team",
    "distributed proofreading", "pgdp.net", "gallica.bnf.fr",
)
OPENING_WINDOW = 150
MAX_KEPT_NOTES = 5
SMALL_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "in", "nor", "of", "on", "or", "the", "to", "with",
    "de", "du", "des", "la", "le", "les", "et", "à", "au", "aux", "en", "un", "une", "sur", "dans",
}


# --------------------------------------------------------------------------- small helpers


def roman_to_int(text: str) -> int | None:
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total, previous = 0, 0
    for ch in reversed(text.upper()):
        if ch not in values:
            return None
        value = values[ch]
        total = total - value if value < previous else total + value
        previous = max(previous, value)
    return total or None


def numeral_value(text: str) -> int | None:
    text = text.strip().upper()
    if text.isdigit():
        return int(text)
    if text in NUMBER_WORDS:
        return NUMBER_WORDS[text]
    return roman_to_int(text)


def squash_letters(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.lower()) if ch.isalnum())


def smart_title(text: str) -> str:
    """'THE PLANT MEN' -> 'The Plant Men'; text with lower case letters is kept as it is."""
    if any(ch.islower() for ch in text):
        return text.strip()
    words = text.strip().lower().split()
    out = []
    for i, word in enumerate(words):
        if i and word in SMALL_WORDS:
            out.append(word)
        else:
            out.append(word[:1].upper() + word[1:])
    return " ".join(out)


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:60] or "book"


def is_caps_line(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


# --------------------------------------------------------------------------- header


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


def parse_header(source: Source) -> Header:
    header = Header()
    for number, line in enumerate(source.lines, 1):
        if header.start_marker is None and START_RE.match(line):
            header.start_marker = number
        elif END_RE.match(line):
            header.end_marker = number
            break

    limit = header.start_marker or min(source.line_count, 120)
    fields: dict[str, str] = {}
    current = None
    for line in source.lines[:limit]:
        match = FIELD_RE.match(line)
        if match:
            current = match.group(1).lower()
            fields[current] = match.group(2).strip()
        elif current and line.startswith((" ", "\t")) and line.strip():
            fields[current] += " " + line.strip()
        else:
            current = None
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

    if header.start_marker is None:
        header.warnings.append("START marker missing: body start guessed after the header fields; review body.start")
        last_field = max((i for i, line in enumerate(source.lines[:limit], 1) if FIELD_RE.match(line)), default=0)
        header.body_start = min(last_field + 1, source.line_count)
    else:
        header.body_start = header.start_marker + 1
    if header.end_marker is None:
        legacy = next((i for i, line in enumerate(source.lines, 1) if i > header.body_start and LEGACY_END_RE.match(line)), None)
        header.warnings.append("END marker missing: body end guessed; review body.end")
        header.body_end = (legacy - 1) if legacy else source.line_count
    else:
        header.body_end = header.end_marker - 1
    # Trim blank lines at the edges of the body.
    while header.body_start < header.body_end and not source.line(header.body_start).strip():
        header.body_start += 1
    while header.body_end > header.body_start and not source.line(header.body_end).strip():
        header.body_end -= 1
    return header


# --------------------------------------------------------------------------- probes


@dataclass
class Candidate:
    line: int
    text: str
    kind: str  # chapter_word | part_word | roman | number | caps
    number: int | None = None
    word: str | None = None
    inline_title: str | None = None
    next_title: str | None = None  # a short standalone line right after (title on its own line)
    next_title_line: int | None = None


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


@dataclass
class SectionGuess:
    line: int
    kind: str
    title: str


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
    drops: list[tuple[int, int, str]]
    verse: list[tuple[int, int]]
    quote_style: dict[str, int]
    italics: int
    illustrations: dict[str, int]
    notes: list[str]
    works: list[WorkGuess] = field(default_factory=list)

    @property
    def body(self) -> tuple[int, int]:
        return self.header.body_start, self.header.body_end

    def facts(self) -> dict:
        """A compact, JSON-friendly summary for the LLM plan step and reports."""
        return {
            "header": {
                "title": self.header.title, "author": self.header.author, "language": self.header.language,
                "ebook_id": self.header.ebook_id, "release_date": self.header.release_date,
                "illustrator": self.header.illustrator, "warnings": self.header.warnings,
            },
            "body": {"start": self.body[0], "end": self.body[1]},
            "line_width": {"median": self.median_width, "p90": self.wide_width},
            "toc": None if not self.toc else {"lines": [self.toc.first, self.toc.last], "entries": len(self.toc.entries)},
            "heading_candidates": [
                {"line": c.line, "text": c.text.strip()[:80], "kind": c.kind, "number": c.number,
                 "title_line": c.next_title_line}
                for c in self.candidates[:400]
            ],
            "chapters_found": len(self.chapters) + sum(len(c) for _, c in self.parts) + sum(len(w.chapters) for w in self.works),
            "works": [{"line": w.line, "heading_lines": w.heading_lines, "title": w.title, "author": w.author,
                       "chapters": len(w.chapters)} for w in self.works],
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


def paragraph_groups(source: Source, first: int, last: int) -> list[tuple[int, int]]:
    groups, start = [], None
    for n in range(first, last + 1):
        if source.line(n).strip():
            start = n if start is None else start
        elif start is not None:
            groups.append((start, n - 1))
            start = None
    if start is not None:
        groups.append((start, last))
    return groups


def isolated(source: Source, n: int, first: int, last: int) -> bool:
    """A line with a blank line (or the body edge) before it."""
    return n == first or not source.line(n - 1).strip()


def find_candidates(source: Source, first: int, last: int) -> list[Candidate]:
    candidates = []
    for n in range(first, last + 1):
        text = source.line(n)
        stripped = text.strip()
        if not stripped or len(stripped) > 80:
            continue
        candidate = None
        if match := CHAPTER_WORD_RE.match(text):
            title = match.group("title").strip(" .") or None
            candidate = Candidate(n, text, "chapter_word", numeral_value(match.group("num")), match.group("word"), title)
        elif match := PART_WORD_RE.match(text):
            title = match.group("title").strip(" .") or None
            candidate = Candidate(n, text, "part_word", numeral_value(match.group("num")), match.group("word"), title)
        elif isolated(source, n, first, last) and (match := ROMAN_ALONE_RE.match(text)):
            candidate = Candidate(n, text, "roman", roman_to_int(match.group("num")))
        elif isolated(source, n, first, last) and (match := NUMBER_ALONE_RE.match(text)):
            candidate = Candidate(n, text, "number", int(match.group("num")))
        elif isolated(source, n, first, last) and is_caps_line(stripped) and len(stripped) <= 60 and (
            n == last or not source.line(n + 1).strip()
        ):
            candidate = Candidate(n, text, "caps")
        if candidate is None:
            continue
        if candidate.kind != "caps" and not candidate.inline_title:
            nxt = n + 1
            while nxt <= last and nxt <= n + 3 and not source.line(nxt).strip():
                nxt += 1
            if nxt <= last:
                title = source.line(nxt).strip()
                standalone = nxt == last or not source.line(nxt + 1).strip()
                if standalone and 0 < len(title) <= 70 and not CHAPTER_WORD_RE.match(source.line(nxt)) and (
                    is_caps_line(title) or title.istitle()
                ):
                    candidate.next_title, candidate.next_title_line = title, nxt
        candidates.append(candidate)
    return candidates


TOC_WRAP = 2  # lines a contents entry may wrap onto


def find_toc(source: Source, candidates: list[Candidate], first: int, last: int) -> TocBlock | None:
    """A dense run of heading-like lines (>= 3 close to each other), optionally after 'Contents'.

    Entries are close when at most one blank line separates them, after at most two lines
    that continue the previous entry (a title wrapped onto the next line)."""
    dense = [c for c in candidates if c.kind in ("chapter_word", "part_word", "roman", "number")]
    best: list[Candidate] = []
    run: list[Candidate] = []

    def close(previous: Candidate, candidate: Candidate) -> bool:
        between = source.span(previous.line + 1, candidate.line - 1)
        wrapped = 0
        while wrapped < len(between) and between[wrapped].strip():
            wrapped += 1
        rest = between[wrapped:]
        return wrapped <= TOC_WRAP and len(rest) <= 1 and not any(line.strip() for line in rest)

    for candidate in dense:
        if run and not close(run[-1], candidate):
            if len(run) > len(best):
                best = run
            run = []
        run.append(candidate)
    if len(run) > len(best):
        best = run
    if len(best) < 3:
        return None
    start = best[0].line
    for n in range(best[0].line - 1, max(first, best[0].line - 6) - 1, -1):
        if CONTENTS_RE.match(source.line(n)):
            start = n
            break
    entries = [(c.number, c.inline_title or "") for c in best]
    return TocBlock(start, best[-1].line, entries)


def longest_sequence(cands: list[Candidate]) -> list[Candidate]:
    """Candidates whose numbers mostly count up by one (restarting at 1 is allowed)."""
    chosen: list[Candidate] = []
    expected = None
    for c in cands:
        if c.number is None:
            continue
        if expected is None or c.number == expected or c.number == 1:
            chosen.append(c)
            expected = c.number + 1
        elif chosen and c.number == chosen[-1].number:
            continue
    return chosen


def guess_label(c: Candidate) -> str:
    if c.kind in ("chapter_word", "part_word"):
        numeral = regex.match(rf"^\s*\S+\s+{NUMERAL}", c.text).group("num")
        return f"{smart_title(c.word or '')} {numeral}"
    return c.text.strip().rstrip(".")


def heading_from(c: Candidate, toc_titles: dict[int, str]) -> HeadingGuess:
    title = c.inline_title
    lines = 1
    if not title and c.next_title:
        title, lines = c.next_title, 2
    toc_title = toc_titles.get(c.number or -1)
    if toc_title and (not title or is_caps_line(title)) and squash_letters(toc_title) == squash_letters(title or toc_title):
        title = toc_title
    return HeadingGuess(c.line, lines, guess_label(c), smart_title(title) if title else None, c.number)


def opening_drops(source: Source, header: Header, toc: TocBlock | None, first: int, last: int) -> tuple[list, list[str]]:
    """Classify paragraph groups of the opening: repeated title, author line, TOC, credits."""
    drops, notes, kept = [], [], []
    title_key = squash_letters(header.title or "")
    author_key = squash_letters(header.author or "")
    for a, b in paragraph_groups(source, first, last):
        text = " ".join(source.line(n).strip() for n in range(a, b + 1))
        key = squash_letters(text)
        lower = text.lower()
        reason = None
        if toc and a >= toc.first and b <= toc.last:
            reason = "plain-text table of contents"
        elif CONTENTS_RE.match(text):
            reason = "plain-text table of contents"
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


def boxed_notes(source: Source, first: int, last: int) -> list[tuple[int, int, str]]:
    """+-----+ boxes containing a transcriber's note, anywhere in the body."""
    drops, n = [], first
    while n <= last:
        if BOX_EDGE_RE.match(source.line(n)):
            end = next((k for k in range(n + 1, min(last, n + 80) + 1) if BOX_EDGE_RE.match(source.line(k))), None)
            if end and "transcriber" in " ".join(source.span(n, end)).lower():
                drops.append((n, end, "transcriber's note"))
                n = end + 1
                continue
        n += 1
    return drops


def merge_drops(drops: list[tuple[int, int, str]], source: Source) -> list[tuple[int, int, str]]:
    """Merge drops with the same reason separated only by blank lines."""
    merged: list[tuple[int, int, str]] = []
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


# --------------------------------------------------------------------------- anthologies

BYLINE_RE = regex.compile(r"^\s*_?\s*[Bb]y\s+(?P<name>[A-Z][\w.'’ -]{1,60}?)\s*_?\s*$")
SEPARATOR_RE = regex.compile(r"^[\s*\-=_.·]+$")
NOT_A_TITLE_END = (".", ",", ";", ":", '"', "”", "'", "’", "?", "!", ")", "—", "-")
CONTENTS_ENTRY_RE = regex.compile(r"^\s*(?P<title>[A-Z][A-Z0-9'’ .,!?&-]{3,}?)\s{2,}\S")


@dataclass
class WorkGuess:
    line: int
    heading_lines: int
    title: str
    author: str
    chapters: list[HeadingGuess] = field(default_factory=list)


def find_works(source: Source, first: int, last: int) -> list[WorkGuess]:
    """Stories of an anthology or magazine: a title line (and maybe a subtitle) above a `By Author` line.

    Two bylines at least: a single one is a novel's title page.
    """
    works = []
    for n in range(first, last + 1):
        match = BYLINE_RE.match(source.line(n))
        if not match or not isolated(source, n, first, last):
            continue
        above: list[tuple[int, str]] = []
        i, blanks = n - 1, 0
        while i >= first and len(above) < 2:
            text = source.line(i).strip()
            if not text:
                blanks += 1
                if blanks > 2:
                    break
            elif len(text) > 70 or text.endswith(NOT_A_TITLE_END) or SEPARATOR_RE.match(text) or text.startswith("["):
                break
            else:
                above.insert(0, (i, text))
                blanks = 0
            i -= 1
        while above and not isolated(source, above[0][0], first, last):
            above.pop(0)  # the end of a paragraph, not a title
        if not above:
            continue
        title = smart_title(above[0][1])
        if len(above) == 2:
            title = f"{title} ({smart_title(above[1][1])})"
        works.append(WorkGuess(above[0][0], len(above) + 1, title, match.group("name").strip()))
    return works if len(works) >= 2 else []


def chapters_between(cands: list[Candidate], start: int, end: int, toc_titles: dict[int, str]) -> list[HeadingGuess]:
    """The best numbered chapter sequence among candidates in [start, end)."""
    inside = [c for c in cands if start <= c.line < end]
    families = {kind: [c for c in inside if c.kind == kind] for kind in ("chapter_word", "roman", "number")}
    sequences = {kind: longest_sequence(found) for kind, found in families.items()}
    best = max(sequences, key=lambda k: (len(sequences[k]), k == "chapter_word"))
    return [heading_from(c, toc_titles) for c in sequences[best]] if len(sequences[best]) >= 2 else []


def contents_back_sections(source: Source, first: int, works: list[WorkGuess], last: int) -> list[SectionGuess]:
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
            if text and len(text) < 70 and squash_letters(text) == key and isolated(source, m, first, last):
                found.append(SectionGuess(m, "other", smart_title(text)))
                break
    return found


def find_verse(source: Source, first: int, last: int, median: int, skip: set[int]) -> list[tuple[int, int]]:
    """Runs of >= 3 short, indented lines of varying length: probably verse."""
    blocks = []
    for a, b in paragraph_groups(source, first, last):
        if b - a < 2 or a in skip:
            continue
        rows = source.span(a, b)
        if all(r.startswith("  ") for r in rows) and max(len(r.strip()) for r in rows) < 0.75 * median:
            lengths = [len(r.strip()) for r in rows]
            if statistics.pstdev(lengths) > 3:
                blocks.append((a, b))
    return blocks


def analyse(source: Source) -> Analysis:
    header = parse_header(source)
    first, last = header.body_start, header.body_end
    widths = sorted(len(line) for line in source.span(first, last) if line.strip())
    median = int(statistics.median(widths)) if widths else 70
    wide = widths[int(len(widths) * 0.9)] if widths else 70
    notes = list(header.warnings)

    candidates = find_candidates(source, first, last)
    toc = find_toc(source, candidates, first, last)
    toc_lines = set(range(toc.first, toc.last + 1)) if toc else set()
    body_cands = [c for c in candidates if c.line not in toc_lines]
    toc_titles = {num: title for num, title in (toc.entries if toc else []) if num and title}

    works = find_works(source, first, last)
    for i, work in enumerate(works):  # chapter numbers restart in each story
        end = works[i + 1].line if i + 1 < len(works) else last + 1
        work.chapters = chapters_between(body_cands, work.line + work.heading_lines, end, {})

    families = {kind: [c for c in body_cands if c.kind == kind] for kind in ("chapter_word", "roman", "number")}
    sequences = {kind: longest_sequence(cands) for kind, cands in families.items()}
    best_kind = max(sequences, key=lambda k: (len(sequences[k]), k == "chapter_word"))
    chapter_cands = sequences[best_kind] if len(sequences[best_kind]) >= 2 else []
    part_cands = longest_sequence([c for c in body_cands if c.kind == "part_word"])
    if len(part_cands) < 2:
        part_cands = []
    if works:  # an anthology: chapters belong to the stories
        chapter_cands = [c for c in body_cands if c.line in {ch.line for w in works for ch in w.chapters}]
        part_cands = []

    chapters = [] if works else [heading_from(c, toc_titles) for c in chapter_cands]
    parts: list[tuple[HeadingGuess, list[HeadingGuess]]] = []
    if part_cands and chapters:
        for i, p in enumerate(part_cands):
            end = part_cands[i + 1].line if i + 1 < len(part_cands) else last + 1
            inside = [ch for ch in chapters if p.line < ch.line < end]
            parts.append((heading_from(p, {}), inside))
        chapters_before = [ch for ch in chapters if ch.line < part_cands[0].line]
        if chapters_before:
            notes.append(f"{len(chapters_before)} chapter(s) before the first part were left out of the parts; review")
            parts = []
    main = [ch for _, chs in parts for ch in chs] or chapters
    first_main = (parts[0][0].line if parts else main[0].line) if main else None
    last_main = main[-1].line if main else None
    if works:
        first_main, last_main = works[0].line, works[-1].line

    front, back = [], []
    heading_lines = {c.line for c in chapter_cands} | {c.line for c in part_cands}
    for c in body_cands:
        if c.kind != "caps" or c.line in heading_lines or c.line in {h.line + 1 for h in main}:
            continue
        key = c.text.strip().strip(".").lower()
        if first_main and c.line < first_main and key in FRONT_KINDS:
            front.append(SectionGuess(c.line, FRONT_KINDS[key], smart_title(c.text.strip().strip("."))))
        elif last_main and c.line > last_main and key in BACK_KINDS:
            back.append(SectionGuess(c.line, BACK_KINDS[key], smart_title(c.text.strip().strip("."))))

    if works:
        known = {s.line for s in back}
        back += [s for s in contents_back_sections(source, first, works, last) if s.line not in known]
        back.sort(key=lambda s: s.line)
        notes.append(f"anthology: {len(works)} stories found from their bylines; review titles and authors")

    first_node = min([s.line for s in front] + ([first_main] if first_main else []), default=None)
    # Only the opening is searched for repeated titles and credits: never a whole story.
    opening_end = min((first_node - 1) if first_node else last, first + OPENING_WINDOW)
    drops, opening_notes = opening_drops(source, header, toc, first, opening_end)
    notes += opening_notes if first_node else []
    drops += boxed_notes(source, first, last)
    if toc and toc.first <= opening_end and (first_node is None or toc.last < first_node):
        # A contents list that starts in the opening is dropped whole, even past the window.
        drops.append((toc.first, toc.last, "plain-text table of contents"))
    drops = merge_drops(drops, source)
    if toc and not any(a <= toc.first and toc.last <= b for a, b, _ in drops):
        notes.append(f"a table of contents was found at lines {toc.first}-{toc.last} but not dropped; review")

    dropped = {n for a, b, _ in drops for n in range(a, b + 1)}
    verse = [v for v in find_verse(source, first, last, median, dropped) if not any(n in dropped for n in range(*v))]

    body_text = "\n".join(source.span(first, last))
    quote_style = {
        "straight_double": body_text.count('"'), "curly_double": body_text.count("“") + body_text.count("”"),
        "guillemets": body_text.count("«"), "straight_single": body_text.count("'"),
    }
    italics = len(regex.findall(r"(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])", body_text, regex.S))
    illustrations = {
        "bare": len(regex.findall(r"(?m)^\s*\[Illustration\]\s*$", body_text, regex.I)),
        "with_caption": len(regex.findall(r"\[Illustration(?::|\]\s*\S)", body_text, regex.I)),
    }
    if not main and not works:
        notes.append("no chapter headings found: the whole body becomes one untitled text")
    if toc and main and len(toc.entries) != len(main):
        notes.append(f"the table of contents lists {len(toc.entries)} entries, {len(main)} chapters were found")

    return Analysis(header, source, median, wide, candidates, toc, chapters if not parts else [], parts, front,
                    back, drops, verse, quote_style, italics, illustrations, notes, works)


# --------------------------------------------------------------------------- draft config


def draft_config(analysis: Analysis, source_file: str = "book.txt") -> BookConfig:
    header = analysis.header

    def node(h: HeadingGuess) -> dict:
        data = {"line": h.line, "label": h.label}
        if h.heading_lines != 1:
            data["heading_lines"] = h.heading_lines
        if h.title:
            data["title"] = h.title
        return data

    structure: dict = {}
    if analysis.front:
        structure["front"] = [{"line": s.line, "kind": s.kind, "title": s.title} for s in analysis.front]
    if analysis.works:
        structure["works"] = [
            {"line": w.line, "heading_lines": w.heading_lines, "title": w.title, "author": w.author,
             **({"chapters": [node(c) for c in w.chapters]} if w.chapters else {})}
            for w in analysis.works
        ]
    elif analysis.parts:
        structure["parts"] = [{**node(p), "chapters": [node(c) for c in chs]} for p, chs in analysis.parts]
    elif analysis.chapters:
        structure["chapters"] = [node(c) for c in analysis.chapters]
    if analysis.back:
        structure["back"] = [{"line": s.line, "kind": s.kind, "title": s.title} for s in analysis.back]

    meta = {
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

    data = {
        "source": {"file": source_file, "sha256": analysis.source.sha256},
        "meta": meta,
        "body": {"start": header.body_start, "end": header.body_end},
        "structure": structure,
        "drop": [{"lines": [a, b], "reason": reason} for a, b, reason in analysis.drops],
        "blocks": [{"lines": [a, b], "kind": "verse"} for a, b in analysis.verse],
    }
    return parse_config(data)
