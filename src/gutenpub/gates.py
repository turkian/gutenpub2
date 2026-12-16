"""Deterministic gates run on a book.yaml before any LLM review (design D7).

Errors must be fixed (invalid config, lost or changed text, EPUBCheck errors).
Warnings point at likely structure problems (table of contents mismatch, paragraph
outliers, text kept before the first heading, empty sections).
Thresholds were measured on the sample books: correct books stay under 1,500 characters
per paragraph and have almost no full one-line paragraphs ending mid-sentence.
"""

from __future__ import annotations

import statistics
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gutenpub.analyse import Analysis
from gutenpub.audit import audit_content
from gutenpub.blocks import BookContent, Paragraph, plain
from gutenpub.cleanup import clean_book
from gutenpub.config import BookConfig, Chapter, ConfigError, Part
from gutenpub.cover import text_cover
from gutenpub.epub import build_time, epub_files, write_epub
from gutenpub.epubcheck import run_epubcheck
from gutenpub.issues import PIPELINE_CODES, GateIssue
from gutenpub.package_audit import audit_package
from gutenpub.pages import render_book
from gutenpub.rules import library_rule, matching_lines
from gutenpub.source import Source
from gutenpub.text import numeral_value
from gutenpub.validation import validate_against_source

LONG_PARAGRAPH_MIN = 2500
LONG_PARAGRAPH_FACTOR = 15
LONG_PARAGRAPH_MAX = 6000  # the cap matters when the whole book is one merged paragraph
ONE_LINE_SHARE = 0.3
ONE_LINE_MIN_PARAGRAPHS = 20
BROKEN_LINE_MIN_CHARS = 45
SENTENCE_END = tuple('.!?:;»”"’)…—-')


@dataclass
class GateReport:
    issues: list[GateIssue] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    content: BookContent | None = None
    hints: list[str] = field(default_factory=list)  # suspicions for the reviewer to judge

    @property
    def errors(self) -> list[GateIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def book_errors(self) -> list[GateIssue]:
        """Errors book.yaml can fix (everything but gutenpub's own faults)."""
        return [i for i in self.errors if i.code not in PIPELINE_CODES]

    @property
    def pipeline_faults(self) -> list[GateIssue]:
        return [i for i in self.issues if i.code in PIPELINE_CODES]

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_data(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stats": self.stats,
            "issues": [vars(i) for i in self.issues],
            "hints": self.hints,
        }


def chapter_count(config: BookConfig) -> int:
    return sum(len(w.chapters) + sum(len(p.chapters) for p in w.parts) for w in config.structure.works)


def heading_number(node: Chapter | Part) -> int | None:
    """The number in a heading label: 'Chapter XII' -> 12, 'Chapitre 3' -> 3, 'IV.' -> 4."""
    words = (node.label or node.title or "").replace(".", " ").split()
    return numeral_value(words[-1]) if words else None


def check_numbering(config: BookConfig) -> list[GateIssue]:
    """Chapters or parts whose numbers go back or repeat within one list: the contents would read
    out of order (typically several works flattened into one list). One error per list."""
    issues: list[GateIssue] = []

    def scan(nodes: Sequence[Chapter | Part], where: str) -> None:
        previous: tuple[int, str] | None = None
        seen: dict[str, int] = {}
        for node in nodes:
            label = (node.label or node.title or "").strip()
            number = heading_number(node)
            problem = None
            if label and label in seen:
                problem = f"“{label}” appears twice (lines {seen[label]} and {node.line})"
            elif number is not None and previous and number <= previous[0]:
                problem = f"the numbering goes back from “{previous[1]}” to “{label}”"
            if problem:
                issues.append(
                    GateIssue(
                        "toc_numbering",
                        f"{where}: {problem}, so the contents would read out of order. If the book "
                        "collects several works (an anthology, a magazine issue, a collection), put "
                        "each one under `structure.works` "
                        "with its title, author and its own chapters; otherwise fix the chapter list.",
                        "error",
                        node.line,
                    )
                )
                return
            seen.setdefault(label, node.line)
            if number is not None:
                previous = (number, label)

    for work in config.structure.works:
        scan(work.parts, f"in “{work.title}”" if work.title else "in the part list")
        scan(work.chapters, f"in “{work.title}”" if work.title else "in the chapter list")
        for part in work.parts:
            scan(part.chapters, f"in “{part.title or part.label or 'a part'}”")
    return issues


def check_toc(config: BookConfig, analysis: Analysis | None) -> list[GateIssue]:
    if not analysis or not analysis.toc:
        return []
    entries = len(analysis.toc.entries)
    chapters = chapter_count(config)
    parts = sum(len(w.parts) for w in config.structure.works)
    if entries in (chapters, chapters + parts):
        return []
    return [
        GateIssue(
            "toc_mismatch",
            f"the table of contents (lines {analysis.toc.first}-{analysis.toc.last}) "
            f"lists {entries} entries, "
            f"the structure has {chapters} chapters",
            line=analysis.toc.first,
        )
    ]


def check_paragraphs(content: BookContent) -> tuple[list[GateIssue], dict[str, Any]]:
    issues: list[GateIssue] = []
    paragraphs = [b for s in content.sections() for b in s.blocks if isinstance(b, Paragraph)]
    lengths = [len(plain(p.text)) for p in paragraphs]
    median = statistics.median(lengths) if lengths else 0
    limit = max(LONG_PARAGRAPH_MIN, min(LONG_PARAGRAPH_FACTOR * median, LONG_PARAGRAPH_MAX))
    for paragraph, length in zip(paragraphs, lengths, strict=True):
        if length > limit:
            issues.append(
                GateIssue(
                    "long_paragraph",
                    f"{length} characters (limit {limit:.0f}): paragraphs may have been merged, "
                    "or this is a block",
                    line=paragraph.lines[0],
                )
            )
    for section in content.sections():
        own = [b for b in section.blocks if isinstance(b, Paragraph)]
        if len(own) >= ONE_LINE_MIN_PARAGRAPHS:
            # The signature of a broken file: one-line "paragraphs" that are full lines ending mid-sentence.
            # Short dialogue lines (Verne's whispering gallery) end with punctuation and are not counted.
            broken = [
                p
                for p in own
                if len(p.lines) == 1
                and len(plain(p.text)) >= BROKEN_LINE_MIN_CHARS
                and not plain(p.text).rstrip().endswith(SENTENCE_END)
            ]
            share = len(broken) / len(own)
            if share > ONE_LINE_SHARE:
                issues.append(
                    GateIssue(
                        "one_line_paragraphs",
                        f"{share:.0%} of the paragraphs in {section.path} are single full lines "
                        "ending mid-sentence: "
                        "blank lines probably separate every line, not paragraphs",
                        line=own[0].lines[0],
                    )
                )
    stats = {
        "paragraphs": len(lengths),
        "median_paragraph": median,
        "longest_paragraph": max(lengths, default=0),
    }
    return issues, stats


def check_sections(content: BookContent) -> list[GateIssue]:
    issues: list[GateIssue] = []
    for section in content.sections():
        if section.level == "preamble":
            first, last = section.text_lines or (0, 0)
            issues.append(
                GateIssue(
                    "unplaced_text",
                    f"text before the first heading (lines {first}-{last}) is kept untitled; "
                    "drop it with a reason, or make it a front section",
                    line=first,
                )
            )
        elif section.level in ("chapter", "section") and not section.blocks and not section.children:
            issues.append(GateIssue("empty_section", f"{section.path} has no text", line=section.line))
    return issues


def check_package(
    config: BookConfig, content: BookContent, epubcheck: bool
) -> tuple[list[GateIssue], dict[str, Any]]:
    """Render the EPUB as `build` would (text cover), audit it against the best practices
    and, with `epubcheck`, run EPUBCheck on it."""
    rendered = render_book(config, content, lambda page: f"{page}.xhtml", "../images/cover.jpg")
    cover = text_cover(config.meta.title, config.meta.subtitle, config.meta.author)
    files = epub_files(config.meta, rendered, cover, build_time())
    audit = audit_package(dict(files))
    issues = list(audit.issues)
    if epubcheck:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gate.epub"
            write_epub(path, files)
            result = run_epubcheck(path)
        if not result.available:
            issues.append(GateIssue("epubcheck_unavailable", "; ".join(result.messages)))
        else:
            issues += [
                GateIssue("epubcheck", m, "error")
                for m in result.messages
                if m.startswith(("ERROR", "FATAL"))
            ]
            if not result.ok and not any(i.code == "epubcheck" for i in issues):
                issues.append(GateIssue("epubcheck", f"{result.errors} error(s)", "error"))
    return issues, audit.stats


def rule_hints(config: BookConfig, source: Source) -> list[str]:
    """A hint for each override that matches fewer lines than the built-in rule it replaces:
    a heading the library found may have been lost. It names the first line lost."""
    if config.rules is None:
        return []
    body = [(n, source.line(n)) for n in range(config.body.start, config.body.end + 1)]
    hints = []
    for item in config.rules.items:
        base = library_rule(item.id)
        if item.origin != "override" or base is None:
            continue
        theirs = matching_lines(base, body)
        ours = set(matching_lines(item.to_rule(), body))
        if len(ours) < len(theirs):
            lost = [n for n in theirs if n not in ours] or theirs
            hints.append(
                f"line {lost[0]}: rule {item.id} (override) matches {len(ours)} line(s) where the "
                f"built-in rule matched {len(theirs)}; check that no heading was lost"
            )
    return hints


def run_gates(
    config: BookConfig, source: Source, *, analysis: Analysis | None = None, epubcheck: bool = True
) -> GateReport:
    """Every deterministic check of a book.yaml; stops at the config checks when they fail."""
    report = GateReport()
    try:
        validate_against_source(config, source)
    except ConfigError as error:
        report.issues = [GateIssue("config", str(issue), "error") for issue in error.issues]
        return report
    content = clean_book(config, source)
    report.content = content
    report.issues += [GateIssue("visible_text", str(issue), "error", issue.line) for issue in content.issues]
    report.issues += check_numbering(config)
    report.issues += check_toc(config, analysis)
    paragraph_issues, stats = check_paragraphs(content)
    report.issues += paragraph_issues
    report.issues += check_sections(content)
    book_audit = audit_content(content, source)
    report.issues += book_audit.issues
    report.hints = [*book_audit.hints, *rule_hints(config, source)]
    package_issues, package_stats = check_package(config, content, epubcheck)
    report.issues += package_issues
    report.stats = {
        **stats,
        "chapters": chapter_count(config),
        "removals": len(content.removals),
        **book_audit.stats,
        **package_stats,
    }
    return report
