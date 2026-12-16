"""The checks of a book.yaml that need its source text, and loading a book from its folder.

The schema (config.py) checks a book.yaml on its own; here it is bound to the text it
describes: the source hash, line bounds, reading order, blank heading lines, and patterns,
which are compiled and run with a length limit and a timeout because the LLM writes them.
"""

from __future__ import annotations

from pathlib import Path

import regex

from gutenpub.config import (
    BookConfig,
    ConfigError,
    ConfigIssue,
    NodeRef,
    SourceMismatchError,
    iter_nodes,
    parse_config_text,
)
from gutenpub.source import Source

MAX_PATTERN_LENGTH = 200
PATTERN_TIMEOUT_S = 0.05


def heading_line_numbers(source: Source, ref: NodeRef) -> list[int]:
    """The source lines forming a node's heading: `heading_lines` non-blank lines from `line`."""
    found: list[int] = []
    n = ref.line
    while len(found) < ref.heading_lines and n <= source.line_count:
        if source.line(n).strip():
            found.append(n)
        n += 1
    return found


def check_pattern(
    pattern: str, lines: list[tuple[int, str]], *, limit_length: bool = True
) -> tuple[list[int], str | None]:
    """Compile and run a pattern safely. Return (matching line numbers, problem or None)."""
    if limit_length and len(pattern) > MAX_PATTERN_LENGTH:
        return [], f"pattern longer than {MAX_PATTERN_LENGTH} characters"
    try:
        compiled = regex.compile(pattern)
    except regex.error as error:
        return [], f"pattern does not compile: {error}"
    matches = []
    for number, text in lines:
        try:
            if compiled.search(text, timeout=PATTERN_TIMEOUT_S):
                matches.append(number)
        except TimeoutError:
            return [], f"pattern too slow (over {PATTERN_TIMEOUT_S}s) on line {number}"
    return matches, None


class _SourceCheck:
    """Collects every problem of one config against one source, so all are reported at once."""

    def __init__(self, config: BookConfig, source: Source) -> None:
        self.config = config
        self.source = source
        self.total = source.line_count
        self.start = config.body.start
        self.end = min(config.body.end, self.total)
        self.issues: list[ConfigIssue] = []

    def problem(self, path: str, message: str) -> None:
        self.issues.append(ConfigIssue(path, message))

    def beyond(self, path: str, line: int) -> bool:
        if line > self.total:
            self.problem(path, f"line {line} is beyond the source ({self.total} lines)")
            return True
        return False

    def in_body(self, path: str, line: int) -> bool:
        if self.beyond(path, line):
            return False
        if not self.start <= line <= self.end:
            self.problem(path, f"line {line} is outside the body ({self.start}-{self.end})")
            return False
        return True

    def run(self) -> list[ConfigIssue]:
        self.beyond("body.end", self.config.body.end)
        self.nodes()
        self.drops()
        self.blocks()
        self.rules()
        return self.issues

    def nodes(self) -> None:
        """Headings inside the body, in reading order, on non-blank lines, not running into each other."""
        previous: NodeRef | None = None
        for ref in iter_nodes(self.config.structure):
            if not self.in_body(ref.path, ref.line):
                continue
            if previous is not None and ref.line <= previous.line:
                self.problem(
                    ref.path,
                    f"starts on line {ref.line}, not after {previous.describe()}; "
                    "nodes must be in reading order",
                )
            elif previous is not None:
                heading = heading_line_numbers(self.source, previous)
                if heading and heading[-1] >= ref.line:
                    self.problem(previous.path, f"heading_lines run into {ref.describe()}")
            if not self.source.line(ref.line).strip():
                self.problem(ref.path, f"line {ref.line} is blank; point to the heading text")
            previous = ref

    def drops(self) -> None:
        """Line ranges inside the source; patterns safe and matching at least one line."""
        for i, drop in enumerate(self.config.drop):
            path = f"drop[{i}]"
            if drop.lines is not None:
                for n in drop.lines:
                    self.beyond(path, n)
                continue
            first, last = drop.within or (self.start, self.end)
            scope = [(n, self.source.line(n)) for n in range(first, min(last, self.total) + 1)]
            matches, problem = check_pattern(drop.pattern or "", scope)
            if problem:
                self.problem(f"{path}.pattern", f"{drop.pattern!r}: {problem}")
            elif not matches:
                self.problem(f"{path}.pattern", f"{drop.pattern!r} is unused: it matches no line of the body")

    def blocks(self) -> None:
        """Blocks inside the body and not overlapping."""
        previous: tuple[int, int] | None = None
        for i, block in sorted(enumerate(self.config.blocks), key=lambda item: item[1].lines):
            a, b = block.lines
            for n in (a, b):
                self.in_body(f"blocks[{i}]", n)
            if previous and a <= previous[1]:
                self.problem(f"blocks[{i}]", f"lines {a}-{b} overlap another block")
            previous = block.lines

    def rules(self) -> None:
        """Rule patterns safe; a heading rule captures `num`; a rule written for the book is used.
        A recorded built-in rule may match nothing (most books use one or two of them), and is not
        held to the length limit: the library wrote it, and its number words make it long."""
        if self.config.rules is None:
            return
        body = [(n, self.source.line(n)) for n in range(self.start, self.end + 1)]
        for i, item in enumerate(self.config.rules.items):
            path = f"rules.items[{i}]"
            matches, problem = check_pattern(item.pattern, body, limit_length=item.origin != "builtin")
            if problem:
                self.problem(f"{path}.pattern", f"{item.id}: {item.pattern!r}: {problem}")
                continue
            if item.kind == "heading" and "num" not in regex.compile(item.pattern).groupindex:
                self.problem(
                    f"{path}.pattern", f"{item.id}: a heading rule must capture its number as (?P<num>...)"
                )
            if not matches and item.origin != "builtin":
                self.problem(
                    f"{path}.pattern",
                    f"{item.id}: {item.pattern!r} is unused: it matches no line of the body",
                )


def validate_against_source(config: BookConfig, source: Source) -> None:
    """Checks that need the source text. Raise ConfigError listing every problem."""
    if config.source.sha256 != source.sha256:
        raise SourceMismatchError(
            [
                ConfigIssue(
                    "source.sha256",
                    "the source text changed since book.yaml was written; run `gutenpub init --force` again",
                )
            ]
        )
    issues = _SourceCheck(config, source).run()
    if issues:
        raise ConfigError(issues)


def validate_rules(config: BookConfig, source: Source) -> None:
    """The rule checks alone, before the rules are run on the source. Raise ConfigError."""
    check = _SourceCheck(config, source)
    check.rules()
    if check.issues:
        raise ConfigError(check.issues)


def load_book_config(book_dir: Path) -> tuple[BookConfig, Source]:
    """Load books/<slug>/book.yaml and its source, with every check applied.

    Raises ConfigError, never OSError, so the command line reports a missing or unreadable
    file as a book.yaml problem with its path.
    """
    path = book_dir / "book.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError([ConfigIssue("", f"cannot read {path}: {error}")]) from error
    config = parse_config_text(text)
    source_path = book_dir / config.source.file
    try:
        source = Source.read(source_path)
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError([ConfigIssue("source.file", f"cannot read {source_path}: {error}")]) from error
    validate_against_source(config, source)
    return config, source
