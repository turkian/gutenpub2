"""The rule library: named line patterns for headings, removals and blocks (change add-book-rules).

A rule only selects whole source lines; it never rewrites text. The built-in rules below are
what `init` uses on every book. A book can record its own rule set in book.yaml (`rules`):
a rule with a library id replaces the built-in one (`override`), a rule with a new id is
added (`added`). Rules run in `init` only; their matches are written into book.yaml as line
numbers, so `build` never runs a rule.

RULES_VERSION changes whenever a built-in rule changes, so that a book whose recorded rules
are older than the library can be reported (tests pin a hash of the built-in patterns).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import regex
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gutenpub.source import Source
from gutenpub.text import NUMERAL, ROMAN

BlockKind = Literal["verse", "letter", "preformatted", "quote"]
RuleKind = Literal["heading", "drop", "block"]
RuleOrigin = Literal["builtin", "override", "added"]
HeadingLevel = Literal["chapter", "part"]

RULES_VERSION = 1

_REST = r"(?P<rest>[.:\-—–]?\s*(?P<title>.*?))\s*$"


@dataclass(frozen=True)
class Rule:
    """One line pattern. `isolated`: the line must follow a blank line (or the body's edge).
    Heading rules capture `num`, and may capture `title` and `word` ("Chapter", "Part"...)."""

    id: str
    kind: RuleKind
    pattern: str
    level: HeadingLevel = "chapter"
    block: str | None = None  # the block kind of a `block` rule
    origin: RuleOrigin = "builtin"
    reason: str | None = None
    isolated: bool = True

    @property
    def custom(self) -> bool:
        """Written for this book (an override or an addition), not the library's own."""
        return self.origin != "builtin"

    def compiled(self) -> regex.Pattern[str]:
        return _compile(self.pattern)


_CACHE: dict[str, regex.Pattern[str]] = {}


def _compile(pattern: str) -> regex.Pattern[str]:
    if pattern not in _CACHE:
        _CACHE[pattern] = regex.compile(pattern)
    return _CACHE[pattern]


LIBRARY: tuple[Rule, ...] = (
    Rule(
        "heading.chapter_word",
        "heading",
        rf"^\s*(?P<word>CHAPTER|Chapter|CHAPITRE|Chapitre|STAVE|Stave|LETTER|Letter|LETTRE|Lettre)"
        rf"\s+{NUMERAL}{_REST}",
        isolated=False,
    ),
    Rule(
        "heading.part_word",
        "heading",
        rf"^\s*(?P<word>PART|Part|BOOK|Book|PARTIE|Partie|LIVRE|Livre|TOME|Tome|VOLUME|Volume)"
        rf"\s+{NUMERAL}{_REST}",
        level="part",
        isolated=False,
    ),
    Rule("heading.roman_alone", "heading", rf"^\s*(?P<num>{ROMAN})\.?\s*$"),
    Rule("heading.number_alone", "heading", r"^\s*(?P<num>\d{1,3})\.?\s*$"),
)
LIBRARY_IDS = frozenset(rule.id for rule in LIBRARY)


def library_rule(rule_id: str) -> Rule | None:
    return next((rule for rule in LIBRARY if rule.id == rule_id), None)


def effective_rules(book_rules: Iterable[Rule] = ()) -> list[Rule]:
    """The library merged with a book's rules by id, in the order they are tried.

    Added rules come first (they were written for this book); then each library rule, or the
    book's rule with the same id (an override, or a recorded copy of the built-in). A library
    rule the book does not list is used as it is. An override keeps the library rule's
    `isolated` setting: a rule cannot turn the blank-line check off.
    """
    by_id = {rule.id: rule for rule in book_rules}
    added = [rule for rule in by_id.values() if rule.id not in LIBRARY_IDS]
    merged = []
    for base in LIBRARY:
        rule = by_id.get(base.id, base)
        merged.append(
            Rule(
                rule.id,
                base.kind,
                rule.pattern,
                base.level,
                base.block,
                rule.origin,
                rule.reason,
                base.isolated,
            )
        )
    return [*added, *merged]


def heading_rules(rules: Iterable[Rule]) -> list[Rule]:
    return [rule for rule in rules if rule.kind == "heading"]


def matching_lines(rule: Rule, lines: Iterable[tuple[int, str]]) -> list[int]:
    """The numbers of the lines `rule` matches (no blank-line check: that is the heading probe's)."""
    compiled = rule.compiled()
    return [number for number, text in lines if compiled.search(text)]


@dataclass(frozen=True)
class RuleSpan:
    """A run of consecutive lines matched by a drop or block rule."""

    first: int
    last: int
    rule: Rule


def runs(numbers: list[int]) -> list[tuple[int, int]]:
    """[3, 4, 5, 9] -> [(3, 5), (9, 9)]."""
    spans: list[tuple[int, int]] = []
    for n in numbers:
        if spans and n == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], n)
        else:
            spans.append((n, n))
    return spans


def rule_spans(
    rules: Iterable[Rule], source: Source, first: int, last: int, kind: RuleKind
) -> list[RuleSpan]:
    """Each run of lines in [first, last] that a `kind` rule (drop or block) matches, in line order."""
    body = [(n, source.line(n)) for n in range(first, last + 1)]
    spans = [
        RuleSpan(a, b, rule)
        for rule in rules
        if rule.kind == kind
        for a, b in runs(matching_lines(rule, body))
    ]
    return sorted(spans, key=lambda span: span.first)


def overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def unclaimed[T: tuple[int, int] | tuple[int, int, str]](ranges: list[T], spans: list[RuleSpan]) -> list[T]:
    """The ranges (first, last, ...) that no rule span overlaps: where a rule written for the
    book claims a line, it wins over the heuristics."""
    return [r for r in ranges if not any(overlaps((r[0], r[1]), (s.first, s.last)) for s in spans)]


def recorded(rules: Iterable[Rule], source: Source, first: int, last: int) -> list[dict[str, object]]:
    """The rule set as book.yaml records it (`rules.items`), each rule with its match count."""
    body = [(n, source.line(n)) for n in range(first, last + 1)]
    items: list[dict[str, object]] = []
    for rule in rules:
        item: dict[str, object] = {
            "id": rule.id,
            "kind": rule.kind,
            "origin": rule.origin,
            "pattern": rule.pattern,
        }
        if rule.kind == "heading" and rule.level != "chapter":
            item["level"] = rule.level
        if rule.block:
            item["block"] = rule.block
        if rule.reason:
            item["reason"] = rule.reason
        item["matches"] = len(matching_lines(rule, body))
        items.append(item)
    return items


# --------------------------------------------------------------------------- book.yaml `rules`


class RuleEntry(BaseModel):
    """A line pattern of this book: a library rule as recorded (`builtin`), a library rule
    replaced for this book (`override`, same id), or a new one (`added`). See docs/book-yaml.md."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^(heading|drop|block)\.[a-z0-9_]+$", description='e.g. "heading.number_alone".')
    kind: RuleKind
    origin: RuleOrigin
    pattern: str = Field(
        min_length=1,
        description="Regex matched against each whole line. A heading rule captures `num`, and may "
        "capture `title` and `word`.",
    )
    level: HeadingLevel | None = Field(default=None, description="Heading rules: chapter (default) or part.")
    block: BlockKind | None = Field(default=None, description="Block rules: the kind of block.")
    reason: str | None = Field(default=None, description="Why the book needs it; required unless builtin.")
    matches: int | None = Field(default=None, ge=0, description="Lines of the body it matched (set by init).")

    @model_validator(mode="after")
    def _consistent(self) -> RuleEntry:
        if self.id.split(".")[0] != self.kind:
            raise ValueError(f"id {self.id!r} must start with its kind ({self.kind}.)")
        base = library_rule(self.id)
        if self.origin == "added" and base:
            raise ValueError(f"{self.id} is a library rule: use origin override to replace it")
        if self.origin != "added" and not base:
            raise ValueError(f"{self.id} is not a library rule: use origin added for a new rule")
        if self.origin != "builtin" and not (self.reason or "").strip():
            raise ValueError(f"{self.id}: an {self.origin} rule needs a reason")
        if (self.block is None) == (self.kind == "block"):
            raise ValueError(f"{self.id}: `block` is required for a block rule, and only for one")
        if self.level is not None and self.kind != "heading":
            raise ValueError(f"{self.id}: `level` only applies to a heading rule")
        if base and self.level not in (None, base.level):
            raise ValueError(f"{self.id}: an override keeps the library rule's level ({base.level})")
        return self

    def to_rule(self) -> Rule:
        return Rule(
            self.id,
            self.kind,
            self.pattern,
            level=self.level or "chapter",
            block=self.block,
            origin=self.origin,
            reason=self.reason,
        )


class Rules(BaseModel):
    """The book's rule set, as `init` used it (book.yaml `rules`)."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The rules version of the library these rules were recorded from.")
    items: list[RuleEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self) -> Rules:
        ids = [item.id for item in self.items]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"rule ids must be unique: {', '.join(duplicates)}")
        return self

    def to_rules(self) -> list[Rule]:
        return [item.to_rule() for item in self.items]
