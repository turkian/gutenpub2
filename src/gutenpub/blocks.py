"""The semantic block model produced by cleanup and consumed by the HTML renderer.

Inline emphasis is carried inside text as two Private Use Area characters, EM_OPEN and
EM_CLOSE, so that typography rules can run on one plain string. The renderer turns
them into <i>...</i> after escaping.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from gutenpub.gutenberg import GutenbergMatter

EM_OPEN = ""
EM_CLOSE = ""
MARKERS = EM_OPEN + EM_CLOSE


def plain(text: str) -> str:
    """Text without emphasis markers."""
    return text.replace(EM_OPEN, "").replace(EM_CLOSE, "")


@dataclass
class Paragraph:
    text: str
    lines: tuple[int, ...]


@dataclass
class LineBlock:
    """Verse, letters, tables: one entry per source line; "" marks a stanza break."""

    kind: str
    rows: list[str]
    lines: tuple[int, ...]


@dataclass
class Caption:
    text: str
    lines: tuple[int, ...]


@dataclass
class Break:
    lines: tuple[int, ...]


Block = Paragraph | LineBlock | Caption | Break

Level = Literal["preamble", "section", "work", "part", "chapter"]
Placement = Literal["front", "body", "back"]


@dataclass
class Section:
    """A node of the book tree with its own text (before its first child)."""

    level: Level
    path: str
    placement: Placement
    line: int | None = None
    heading_lines: tuple[int, ...] = ()
    label: str | None = None
    title: str | None = None
    kind: str | None = None  # front/back section kind (foreword, appendix...)
    author: str | None = None  # works in a collection
    implicit: bool = False
    text_lines: tuple[int, int] | None = None  # [first, last] of its own text
    blocks: list[Block] = field(default_factory=list)
    children: list[Section] = field(default_factory=list)

    @property
    def heading(self) -> str | None:
        """The display heading: "Label: Title", "Label", "Title" or None."""
        if self.label and self.title:
            return f"{self.label}: {self.title}"
        return self.label or self.title

    def walk(self) -> Iterator[Section]:
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class Removal:
    first: int
    last: int
    reason: str
    count: int  # non-blank lines removed
    moved_to: str | None = None  # page id, when the text is shown on a page of its own instead

    def describe(self) -> str:
        where = f"line {self.first}" if self.first == self.last else f"lines {self.first}-{self.last}"
        return f"{where}: {self.reason} ({self.count} non-blank line{'s' if self.count != 1 else ''})"


@dataclass
class TextIssue:
    """A visible-text check failure."""

    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path} line {self.line}: {self.message}"


@dataclass
class BookContent:
    front: list[Section]
    works: list[Section]
    back: list[Section]
    removals: list[Removal]
    issues: list[TextIssue] = field(default_factory=list)
    gutenberg: GutenbergMatter | None = None  # Project Gutenberg credits and licence (D16)

    def sections(self) -> Iterator[Section]:
        for top in [*self.front, *self.works, *self.back]:
            yield from top.walk()
