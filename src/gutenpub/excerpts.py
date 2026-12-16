"""Targeted, line-numbered excerpts of a book for the LLM (design D7: never the whole book).

The heuristics know where the risk is: body edges, every heading, every removal, paragraph
outliers, and heading-like lines that were not used. Each excerpt shows source lines with
their numbers and, after `->`, what the pipeline made of them.
"""

from __future__ import annotations

from collections.abc import Sequence

from gutenpub.analyse import Analysis
from gutenpub.blocks import BookContent, Paragraph, plain
from gutenpub.config import BookConfig
from gutenpub.rules import matching_lines
from gutenpub.source import Source

REVIEW_BUDGET = 40_000  # characters
PLAN_BUDGET = 40_000
PATCH_RADIUS = 6
MAX_LINE = 110


def numbered(source: Source, first: int, last: int) -> list[str]:
    first, last = max(1, first), min(source.line_count, last)
    return [f"{n:>6}| {source.line(n)[:MAX_LINE]}" for n in range(first, last + 1)]


def short_span(source: Source, first: int, last: int, head: int = 4, tail: int = 2) -> list[str]:
    if last - first + 1 <= head + tail + 1:
        return numbered(source, first, last)
    skipped = last - first + 1 - head - tail
    return [
        *numbered(source, first, first + head - 1),
        f"        … {skipped} lines …",
        *numbered(source, last - tail + 1, last),
    ]


class Budget:
    """Collects excerpt sections until a character budget is used up."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.parts: list[str] = []
        self.size = 0
        self.skipped = 0

    def add(self, title: str, lines: list[str]) -> None:
        text = f"### {title}\n" + "\n".join(lines) + "\n"
        if self.size + len(text) > self.limit:
            self.skipped += 1
            return
        self.parts.append(text)
        self.size += len(text)

    def extend(self, sections: list[tuple[str, list[str]]]) -> None:
        for title, lines in sections:
            self.add(title, lines)

    def text(self) -> str:
        tail = f"\n({self.skipped} more excerpt(s) not shown: budget reached)\n" if self.skipped else ""
        return "\n".join(self.parts) + tail


CONTENTS_LIMIT = 300
DEPTH = {"work": 0, "part": 1, "chapter": 2, "section": 0, "preamble": 0}


def contents_outline(content: BookContent) -> list[str]:
    """The table of contents as the reader will see it, in reading order, with source lines."""
    lines = []
    for section in content.sections():
        if section.level == "preamble" and not section.heading:
            continue
        if section.level == "work" and section.implicit:
            continue
        depth = DEPTH.get(section.level, 0)
        if section.level == "chapter" and not any(
            s.level in ("work", "part") and not getattr(s, "implicit", False) for s in content.sections()
        ):
            depth = 0
        where = f"line {section.line}" if section.line else "no line"
        lines.append(f"    {'  ' * depth}{section.heading or '(untitled)'}  [{section.level}, {where}]")
        if len(lines) >= CONTENTS_LIMIT:
            lines.append("    ... (more entries)")
            break
    return lines or ["    (no headings: the book is one untitled text)"]


CITED_RADIUS = 2
MAX_CITED = 12
MAX_RULE_LINES = 20  # matched lines shown for each rule written for the book


def rule_matches(config: BookConfig, source: Source) -> list[tuple[str, list[str]]]:
    """For each rule overridden or added for this book: its reason and the lines it matched."""
    if config.rules is None:
        return []
    body = [(n, source.line(n)) for n in range(config.body.start, config.body.end + 1)]
    sections = []
    for item in config.rules.items:
        if item.origin == "builtin":
            continue
        matched = matching_lines(item.to_rule(), body)
        lines = [
            f"    reason: {item.reason}",
            f"    pattern: {item.pattern}",
            f"    {len(matched)} matching line(s):",
        ]
        for n in matched[:MAX_RULE_LINES]:
            lines += numbered(source, n, n)
        if len(matched) > MAX_RULE_LINES:
            lines.append(f"        … {len(matched) - MAX_RULE_LINES} more")
        sections.append((f"rule {item.id} ({item.origin}) and the lines it matched", lines))
    return sections


def review_excerpts(
    config: BookConfig,
    content: BookContent,
    source: Source,
    analysis: Analysis | None,
    limit: int = REVIEW_BUDGET,
    cited: Sequence[tuple[int, int]] = (),
) -> str:
    """`cited`: source line ranges named by earlier notes or the audit's hints, shown first so
    the review can answer the open questions they raise."""
    budget = Budget(limit)
    start, end = config.body.start, config.body.end
    budget.add("contents as the reader will see it", contents_outline(content))
    budget.extend(rule_matches(config, source))  # each rule written for this book, and its matches
    shown: list[tuple[int, int]] = []
    for first, last in cited:
        if any(a <= first and last <= b for a, b in shown):
            continue
        if len(shown) == MAX_CITED:
            break
        shown.append((first, last))
        budget.add(
            f"lines {first}-{last}, named in the notes or hints",
            short_span(source, first - CITED_RADIUS, last + CITED_RADIUS, head=12, tail=4),
        )
    budget.add("start of the body", numbered(source, start, start + 7))

    node_lines: set[int] = set()
    for section in content.sections():
        if section.line is None:
            continue
        node_lines.update(section.heading_lines)
        first = (section.heading_lines[-1] if section.heading_lines else section.line) + 1
        while first <= end and not source.line(first).strip():
            first += 1
        lines = numbered(source, section.line, section.line + len(section.heading_lines) - 1)
        lines += numbered(source, first, first + 2)
        lines.append(f"    -> heading: {section.heading or '(none)'} [{section.level}]")
        budget.add(f"{section.path} opening", lines)

    for removal in content.removals:
        if removal.last < start or removal.first > end:
            continue
        lines = short_span(source, removal.first, removal.last)
        lines.append(f"    -> removed: {removal.reason}")
        budget.add(f"removed lines {removal.first}-{removal.last}", lines)

    paragraphs = [b for s in content.sections() for b in s.blocks if isinstance(b, Paragraph)]
    for paragraph in sorted(paragraphs, key=lambda p: -len(p.text))[:3]:
        lines = short_span(source, paragraph.lines[0], paragraph.lines[-1], head=2, tail=1)
        lines.append(f"    -> one paragraph of {len(plain(paragraph.text))} characters")
        budget.add(f"longest paragraph at line {paragraph.lines[0]}", lines)

    heading_like = [
        p
        for p in paragraphs
        if len(p.lines) == 1
        and len(plain(p.text)) <= 40
        and not plain(p.text).rstrip().endswith((".", "!", "?", "»", "”", '"'))
    ]
    for paragraph in heading_like[:10]:
        n = paragraph.lines[0]
        budget.add(
            f"short line kept as a paragraph at line {n}",
            [*numbered(source, n - 1, n + 1), "    -> kept as a paragraph"],
        )

    if analysis:
        unused = [c for c in analysis.candidates if c.line not in node_lines and start <= c.line <= end]
        removed = {n for r in content.removals for n in range(r.first, r.last + 1)}
        for candidate in [c for c in unused if c.line not in removed][:15]:
            budget.add(
                f"heading-like line not used as a heading ({candidate.kind}) at line {candidate.line}",
                numbered(source, candidate.line - 1, candidate.line + 2),
            )

    budget.add("end of the body", numbered(source, end - 5, end))
    return budget.text()


def plan_excerpts(analysis: Analysis, limit: int = PLAN_BUDGET) -> str:
    source = analysis.source
    start, end = analysis.body
    budget = Budget(limit)
    budget.add("start of the body", numbered(source, start, start + 59))
    for candidate in analysis.candidates[:120]:
        budget.add(
            f"heading candidate ({candidate.kind}) at line {candidate.line}",
            numbered(source, candidate.line - 1, candidate.line + 2),
        )
    for first, last in analysis.verse[:10]:
        budget.add(f"verse-like lines {first}-{last}", numbered(source, first, last))
    budget.add("end of the body", numbered(source, end - 29, end + 2))
    return budget.text()


def patch_excerpts(source: Source, lines: list[int], limit: int = PLAN_BUDGET) -> str:
    budget = Budget(limit)
    windows: list[tuple[int, int]] = []
    for n in sorted({n for n in lines if n > 0}):
        a, b = n - PATCH_RADIUS, n + PATCH_RADIUS
        if windows and a <= windows[-1][1] + 1:
            windows[-1] = (windows[-1][0], b)
        else:
            windows.append((a, b))
    for a, b in windows:
        budget.add(f"lines {max(1, a)}-{min(source.line_count, b)}", numbered(source, a, b))
    return budget.text() or "(no line numbers given)"
