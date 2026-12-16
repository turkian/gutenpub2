"""Turn the source text into a tree of sections holding semantic blocks.

Order (design D6): body bounds -> recorded removals -> structure split -> per section:
paragraphs / line blocks / breaks / captions, emphasis -> visible-text check ->
typography profile. Normalising steps never change a visible character; removals
come only from book.yaml (plus illustration markers) and are all logged.
"""

from __future__ import annotations

import regex

from gutenpub import typography
from gutenpub.blocks import (
    EM_CLOSE,
    EM_OPEN,
    MARKERS,
    Block,
    BookContent,
    Break,
    Caption,
    Level,
    LineBlock,
    Paragraph,
    Placement,
    Removal,
    Section,
    TextIssue,
)
from gutenpub.config import Block as BlockConfig
from gutenpub.config import BookConfig, Chapter, NodeRef, Part, Work, iter_nodes
from gutenpub.config import Section as SectionConfig
from gutenpub.gutenberg import gutenberg_matter
from gutenpub.source import Source
from gutenpub.validation import check_pattern, heading_line_numbers

BREAK_RE = regex.compile(r"^\s*(?:(?:\*\s*){3,}|(?:-\s*){4,}|(?:[—–]\s*){2,}|(?:~\s*){3,}|(?:#\s*){3,})$")
EMPHASIS_RE = regex.compile(r"(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])", regex.S)
SPACES_RE = regex.compile(r"[ \t]+")
ILLUSTRATION_RE = regex.compile(
    r"^\[Illustration(?:(?P<colon>:)\s*(?P<inner>.*)\]|\](?P<after>.*))$", regex.S | regex.I
)
BARE_ILLUSTRATION_RE = regex.compile(r"\s*\[Illustration\]\s*", regex.I)
SQUASH_RE = regex.compile(r"[\s_" + MARKERS + "]+")


# --------------------------------------------------------------------------- inline helpers


def join_lines(texts: list[str]) -> str:
    """Join hard-wrapped lines into one paragraph string, collapsing inner spaces."""
    return SPACES_RE.sub(" ", " ".join(t.strip() for t in texts)).strip()


def convert_emphasis(text: str) -> str:
    """`_text_` -> EM_OPEN text EM_CLOSE. Unpaired underscores are kept as they are."""
    return EMPHASIS_RE.sub(lambda m: EM_OPEN + m.group(1) + EM_CLOSE, text)


def convert_emphasis_rows(rows: list[str]) -> list[str]:
    """Emphasis for line blocks: may span rows, so markers are closed and reopened per row."""
    converted = convert_emphasis("\n".join(rows)).split("\n")
    result: list[str] = []
    open_ = False
    for row in converted:
        prefix = EM_OPEN if open_ and row else ""
        for ch in row:
            if ch == EM_OPEN:
                open_ = True
            elif ch == EM_CLOSE:
                open_ = False
        suffix = EM_CLOSE if open_ and row else ""
        result.append(prefix + row + suffix)
    return result


def squash(text: str) -> str:
    """Visible text for the check: no whitespace, no emphasis markers, no underscores."""
    return SQUASH_RE.sub("", text)


def parse_illustration(text: str) -> tuple[bool, str | None]:
    """(is an illustration paragraph, caption or None) for a joined paragraph."""
    match = ILLUSTRATION_RE.match(text)
    if not match:
        return False, None
    caption = match.group("inner") if match.group("colon") else match.group("after")
    caption = (caption or "").strip()
    return True, caption or None


def dedent_rows(rows: list[str]) -> list[str]:
    indents = [len(r) - len(r.lstrip(" ")) for r in rows if r.strip()]
    cut = min(indents, default=0)
    return [r[cut:].rstrip() if r.strip() else "" for r in rows]


# --------------------------------------------------------------------------- removals


class Removals:
    """Lines removed from the book, with the log shown in the build report."""

    def __init__(self) -> None:
        self.reason_by_line: dict[int, str] = {}
        self.log: list[Removal] = []

    def add_range(self, source: Source, first: int, last: int, reason: str) -> None:
        last = min(last, source.line_count)
        if first > last:
            return
        count = 0
        for n in range(first, last + 1):
            self.reason_by_line.setdefault(n, reason)
            count += bool(source.line(n).strip())
        self.log.append(Removal(first, last, reason, count))

    def add_lines(self, source: Source, numbers: list[int], reason: str) -> None:
        if not numbers:
            return
        for n in numbers:
            self.reason_by_line.setdefault(n, reason)
        count = sum(bool(source.line(n).strip()) for n in numbers)
        self.log.append(Removal(min(numbers), max(numbers), reason, count))

    def __contains__(self, line: int) -> bool:
        return line in self.reason_by_line


def collect_removals(config: BookConfig, source: Source) -> Removals:
    removals = Removals()
    start, end = config.body.start, config.body.end
    removals.add_range(source, 1, start - 1, "Project Gutenberg header")
    removals.add_range(source, end + 1, source.line_count, "Project Gutenberg licence and footer")
    for drop in config.drop:
        if drop.lines is not None:
            removals.add_range(source, drop.lines[0], drop.lines[1], drop.reason)
        else:
            first, last = drop.within or (start, end)
            scope = [(n, source.line(n)) for n in range(max(first, start), min(last, end) + 1)]
            matches, _problem = check_pattern(drop.pattern or "", scope)
            removals.add_lines(source, matches, drop.reason)
    return removals


# --------------------------------------------------------------------------- blocks


class BlockBuilder:
    def __init__(self, config: BookConfig, source: Source, removals: Removals) -> None:
        self.config = config
        self.source = source
        self.removals = removals
        self.line_blocks = {b.lines[0]: b for b in config.blocks}
        self.illustration_markers: list[int] = []
        self.dropped_captions: list[int] = []

    def build(self, first: int, last: int) -> list[Block]:
        """The blocks of lines first..last: configured line blocks, paragraphs, breaks, captions."""
        blocks: list[Block] = []
        run: list[int] = []  # lines of the paragraph being read

        def flush() -> None:
            if run:
                blocks.extend(self._paragraph(list(run)))
                run.clear()

        n = first
        while n <= last:
            if n in self.line_blocks:
                flush()
                end = min(self.line_blocks[n].lines[1], last)
                blocks.extend(self._line_block(self.line_blocks[n], n, end))
                n = end + 1
                continue
            if n not in self.removals:
                text = self.source.line(n)
                if not text.strip():
                    flush()
                elif BREAK_RE.match(text) and not run:
                    _add_break(blocks, n)
                else:
                    run.append(n)
            n += 1
        flush()
        self._trim_edge_breaks(blocks)
        return blocks

    def _line_block(self, config: BlockConfig, first: int, last: int) -> list[Block]:
        """A `blocks:` entry of book.yaml: verse and letters keep their lines, quotes are reflowed."""
        numbers = [k for k in range(first, last + 1) if k not in self.removals]
        rows = dedent_rows([self.source.line(k) for k in numbers])
        while rows and not rows[0]:
            rows.pop(0)
            numbers.pop(0)
        while rows and not rows[-1]:
            rows.pop()
            numbers.pop()
        if not rows:
            return []
        if config.kind == "quote":
            # Reflow: one paragraph per blank-separated group, groups kept apart.
            groups: list[list[str]] = [[]]
            for row in rows:
                if row.strip():
                    groups[-1].append(row)
                elif groups[-1]:
                    groups.append([])
            texts = [convert_emphasis(join_lines(g)) for g in groups if g]
            rows = [part for i, t in enumerate(texts) for part in ([""] if i else []) + [t]]
            return [LineBlock("quote", rows, tuple(numbers))]
        if config.kind == "preformatted":
            # A cipher or a table: spacing and every character kept as in the source.
            return [LineBlock("preformatted", rows, tuple(numbers))]
        # Keep the indentation, collapse only the spaces inside each row.
        rows = [r[: len(r) - len(r.lstrip())] + SPACES_RE.sub(" ", r.lstrip()) for r in rows]
        return [LineBlock(config.kind, convert_emphasis_rows(rows), tuple(numbers))]

    def _trim_edge_breaks(self, blocks: list[Block]) -> None:
        """A break at the very start or end of a section carries no meaning: it is removed and logged."""
        reason = "section break at the edge of a section"
        while blocks and isinstance(blocks[0], Break):
            self.removals.add_lines(self.source, list(blocks.pop(0).lines), reason)
        while blocks and isinstance(blocks[-1], Break):
            self.removals.add_lines(self.source, list(blocks.pop().lines), reason)

    def _paragraph(self, numbers: list[int]) -> list[Block]:
        text = join_lines([self.source.line(n) for n in numbers])
        is_illustration, caption = parse_illustration(text)
        if is_illustration:
            if caption is None:
                self.illustration_markers.extend(numbers)
                return []
            if self.config.illustrations.captions == "drop":
                self.dropped_captions.extend(numbers)
                return []
            return [Caption(convert_emphasis(caption), tuple(numbers))]
        if BARE_ILLUSTRATION_RE.search(text):
            text = BARE_ILLUSTRATION_RE.sub(" ", text).strip()
            if not text:
                self.illustration_markers.extend(numbers)
                return []
        return [Paragraph(convert_emphasis(text), tuple(numbers))]


def _add_break(blocks: list[Block], n: int) -> None:
    """A section break line; consecutive break lines make one break."""
    if blocks and isinstance(blocks[-1], Break):
        blocks[-1] = Break((*blocks[-1].lines, n))
    else:
        blocks.append(Break((n,)))


# --------------------------------------------------------------------------- structure


def _own_ranges(
    config: BookConfig, source: Source
) -> tuple[dict[int, tuple[tuple[int, ...], tuple[int, int]]], list[NodeRef]]:
    """For each node (by id): (heading lines, [first, last] of its own text)."""
    refs = list(iter_nodes(config.structure))
    ranges: dict[int, tuple[tuple[int, ...], tuple[int, int]]] = {}
    for i, ref in enumerate(refs):
        heading = tuple(heading_line_numbers(source, ref))
        first = (heading[-1] if heading else ref.line) + 1
        last = refs[i + 1].line - 1 if i + 1 < len(refs) else config.body.end
        ranges[id(ref.node)] = (heading, (first, last))
    return ranges, refs


class _TreeBuilder:
    """Sections for every node of the structure, each holding the blocks of its own text."""

    def __init__(self, config: BookConfig, source: Source, builder: BlockBuilder) -> None:
        self.config = config
        self.source = source
        self.builder = builder
        self.ranges, self.refs = _own_ranges(config, source)

    def node_section(
        self,
        node: SectionConfig | Work | Part | Chapter,
        level: Level,
        path: str,
        placement: Placement,
        *,
        kind: str | None = None,
        author: str | None = None,
    ) -> Section:
        heading, own = self.ranges[id(node)]
        section = Section(
            level=level,
            path=path,
            placement=placement,
            line=node.line,
            heading_lines=heading,
            label=getattr(node, "label", None),
            title=node.title,
            text_lines=own,
            kind=kind,
            author=author,
        )
        section.blocks = self.builder.build(*own)
        if section.label is None and section.title is None:
            section.title = join_lines([self.source.line(n) for n in heading]) or None
        return section

    def front(self) -> list[Section]:
        """Untitled text before the first heading (the preamble), then the front sections."""
        body = self.config.body
        front: list[Section] = []
        if self.refs and self.refs[0].line > body.start:
            text_lines = (body.start, self.refs[0].line - 1)
            pre = Section(level="preamble", path="preamble", placement="front", text_lines=text_lines)
            pre.blocks = self.builder.build(*text_lines)
            if pre.blocks:
                front.append(pre)
        for i, sec in enumerate(self.config.structure.front):
            front.append(self.node_section(sec, "section", f"structure.front[{i}]", "front", kind=sec.kind))
        return front

    def work(self, work: Work, path: str) -> Section:
        if work.line is not None:
            section = self.node_section(work, "work", path, "body", author=work.author)
        else:
            section = Section(level="work", path=path, placement="body", title=work.title, implicit=True)
            if not self.refs:
                section.text_lines = (self.config.body.start, self.config.body.end)
                section.blocks = self.builder.build(*section.text_lines)
        for p, part in enumerate(work.parts):
            psec = self.node_section(part, "part", f"{path}.parts[{p}]", "body")
            for c, chap in enumerate(part.chapters):
                psec.children.append(
                    self.node_section(chap, "chapter", f"{path}.parts[{p}].chapters[{c}]", "body")
                )
            section.children.append(psec)
        for c, chap in enumerate(work.chapters):
            section.children.append(self.node_section(chap, "chapter", f"{path}.chapters[{c}]", "body"))
        return section

    def build(self) -> tuple[list[Section], list[Section], list[Section]]:
        structure = self.config.structure
        front = self.front()
        implicit_single = len(structure.works) == 1 and structure.works[0].implicit
        works = [
            self.work(work, "structure" if implicit_single else f"structure.works[{w}]")
            for w, work in enumerate(structure.works)
        ]
        back = [
            self.node_section(sec, "section", f"structure.back[{i}]", "back", kind=sec.kind)
            for i, sec in enumerate(structure.back)
        ]
        return front, works, back


def build_tree(
    config: BookConfig, source: Source, builder: BlockBuilder
) -> tuple[list[Section], list[Section], list[Section]]:
    """(front, works, back) sections in reading order."""
    return _TreeBuilder(config, source, builder).build()


# --------------------------------------------------------------------------- visible-text check


def _expected_caption(text: str) -> str:
    is_illustration, caption = parse_illustration(text)
    return caption or "" if is_illustration else BARE_ILLUSTRATION_RE.sub(" ", text)


def check_visible_text(content: BookContent, source: Source, removals: Removals) -> list[TextIssue]:
    """Every kept line belongs to a block, and each block shows exactly its lines' text."""
    issues: list[TextIssue] = []
    owned: set[int] = set()
    for section in content.sections():
        owned.update(section.heading_lines)
        for block in section.blocks:
            owned.update(block.lines)
            raw = [source.line(n) for n in block.lines]
            if isinstance(block, Break):
                continue
            if isinstance(block, Paragraph | Caption):
                expected, actual = _expected_caption(join_lines(raw)), block.text
            else:
                expected, actual = "".join(raw), "".join(block.rows)
            want, got = squash(expected), squash(actual)
            if want != got:
                at = next(
                    (i for i, (a, b) in enumerate(zip(want, got, strict=False)) if a != b),
                    min(len(want), len(got)),
                )
                issues.append(
                    TextIssue(
                        section.path,
                        block.lines[0],
                        f"text changed: expected …{want[max(0, at - 15) : at + 25]}… "
                        f"got …{got[max(0, at - 15) : at + 25]}…",
                    )
                )
        if section.text_lines:
            first, last = section.text_lines
            issues += [
                TextIssue(section.path, n, f"line lost: {source.line(n).strip()[:60]!r}")
                for n in range(first, last + 1)
                if n not in owned and n not in removals and source.line(n).strip()
            ]
    return issues


# --------------------------------------------------------------------------- entry point


def clean_book(config: BookConfig, source: Source, *, apply_typography: bool = True) -> BookContent:
    """Build the section tree with blocks, run the visible-text check, then typography."""
    removals = collect_removals(config, source)
    builder = BlockBuilder(config, source, removals)
    front, works, back = build_tree(config, source, builder)
    removals.add_lines(source, builder.illustration_markers, "illustration marker without caption")
    removals.add_lines(
        source, builder.dropped_captions, "illustration caption (illustrations.captions: drop)"
    )
    content = BookContent(front=front, works=works, back=back, removals=removals.log)
    content.gutenberg = gutenberg_matter(config, source)
    if content.gutenberg:
        for removal in removals.log:
            if removal.first == 1 and removal.last == config.body.start - 1:
                removal.moved_to = "gutenberg"
            elif (
                removal.first == config.body.end + 1
                and removal.last == source.line_count
                and content.gutenberg.licence
            ):
                removal.moved_to = "licence"
    content.issues = check_visible_text(content, source, removals)
    if apply_typography:
        typography.apply_profile(content, config.typography_profile)
    return content
