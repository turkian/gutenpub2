"""The book.yaml format: schema, loading and validation.

book.yaml is the only artifact the LLM may change, so it is handled as untrusted
input: unknown keys are rejected, every problem is reported with its path, and the
checks that need the source text (line bounds, order, hash, regex safety) run when
the config is bound to its source (see `validate_against_source`).

Structure is a tree: works > parts > chapters, plus front and back matter. Any level
may be left out. `chapters:` or `parts:` at the top of `structure` are shorthand for
one implicit (untitled) work; the loader fills that work in.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import regex
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from gutenpub.source import Source

SCHEMA_VERSION = 1
MAX_PATTERN_LENGTH = 200
PATTERN_TIMEOUT_S = 0.05

BCP47 = r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$"

SectionKind = Literal[
    "title",
    "dedication",
    "epigraph",
    "foreword",
    "preface",
    "introduction",
    "prologue",
    "epilogue",
    "afterword",
    "appendix",
    "notes",
    "glossary",
    "other",
]
BlockKind = Literal["verse", "letter", "preformatted", "quote"]


# --------------------------------------------------------------------------- errors


@dataclass(frozen=True)
class ConfigIssue:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


class ConfigError(Exception):
    """book.yaml is invalid. `issues` lists every problem found."""

    def __init__(self, issues: list[ConfigIssue]):
        self.issues = issues
        super().__init__("invalid book.yaml:\n" + "\n".join(f"  - {i}" for i in issues))


class SourceMismatchError(ConfigError):
    """The source text changed after book.yaml was written."""


# --------------------------------------------------------------------------- models


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(_Strict):
    file: str = "book.txt"
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="SHA-256 of the normalised source text.")


class Meta(_Strict):
    title: str = Field(min_length=1)
    author: str = Field(min_length=1)
    language: str = Field(pattern=BCP47, description="BCP 47 language tag, e.g. en or fr.")
    subtitle: str | None = None
    gutenberg_id: int | None = Field(default=None, ge=1)
    release_date: str | None = None
    illustrator: str | None = None


class Body(_Strict):
    start: int = Field(ge=1, description="First line of the book body (after the Gutenberg header).")
    end: int = Field(ge=1, description="Last line of the book body (before the licence).")

    @model_validator(mode="after")
    def _ordered(self) -> Body:
        if self.start > self.end:
            raise ValueError(f"start ({self.start}) is after end ({self.end})")
        return self


class _Node(_Strict):
    line: int = Field(ge=1, description="Line of the heading in the source.")
    heading_lines: int = Field(
        default=1, ge=1, le=6, description="Non-blank source lines that form the heading, from `line`."
    )
    label: str | None = Field(default=None, description='Numbering, e.g. "Chapter I".')
    title: str | None = Field(default=None, description='Heading text, e.g. "The Plant Men".')


class Chapter(_Node):
    pass


class Part(_Node):
    chapters: list[Chapter] = Field(default_factory=list)


class Section(_Node):
    """Front or back matter: foreword, preface, epilogue, appendix..."""

    kind: SectionKind = "other"


class Work(_Strict):
    line: int | None = Field(default=None, ge=1, description="Heading line; omit for an implicit work.")
    heading_lines: int = Field(default=1, ge=1, le=6)
    title: str | None = None
    author: str | None = None
    parts: list[Part] = Field(default_factory=list)
    chapters: list[Chapter] = Field(default_factory=list)

    @property
    def implicit(self) -> bool:
        return self.line is None and self.title is None

    @model_validator(mode="after")
    def _parts_or_chapters(self) -> Work:
        if self.parts and self.chapters:
            raise ValueError("a work has either parts or chapters, not both (put chapters inside parts)")
        return self


class Structure(_Strict):
    front: list[Section] = Field(default_factory=list)
    works: list[Work] = Field(default_factory=list)
    parts: list[Part] = Field(default_factory=list, description="Shorthand for one implicit work.")
    chapters: list[Chapter] = Field(default_factory=list, description="Shorthand for one implicit work.")
    back: list[Section] = Field(default_factory=list)

    @model_validator(mode="after")
    def _fill_implicit_work(self) -> Structure:
        if (self.parts or self.chapters) and self.works:
            raise ValueError("use either works, or top-level parts/chapters, not both")
        if not self.works:
            self.works = [Work(parts=self.parts, chapters=self.chapters)]
        self.parts = []
        self.chapters = []
        return self


class Drop(_Strict):
    """A deliberate removal: a line range, or every line matching a pattern."""

    lines: tuple[int, int] | None = Field(default=None, description="[first, last] inclusive.")
    pattern: str | None = Field(default=None, description="Regex; every matching line is removed.")
    within: tuple[int, int] | None = Field(default=None, description="Limit `pattern` to [first, last].")
    reason: str = Field(min_length=1, description="Why this text is removed (shown in the build report).")

    @model_validator(mode="after")
    def _one_target(self) -> Drop:
        if (self.lines is None) == (self.pattern is None):
            raise ValueError("give exactly one of `lines` or `pattern`")
        if self.within is not None and self.pattern is None:
            raise ValueError("`within` only applies to `pattern`")
        for name in ("lines", "within"):
            rng = getattr(self, name)
            if rng is not None and (rng[0] < 1 or rng[0] > rng[1]):
                raise ValueError(f"`{name}` must be [first, last] with 1 <= first <= last")
        if not self.reason.strip():
            raise ValueError("`reason` must not be blank")
        return self


class Block(_Strict):
    """Lines set apart from the text: `verse`, `letter` and `preformatted` keep their line breaks
    (preformatted also its spacing); `quote` reflows each blank-separated group into a
    paragraph, for verse or a footnote that the plain text wraps like prose."""

    lines: tuple[int, int]
    kind: BlockKind = "verse"

    @model_validator(mode="after")
    def _range(self) -> Block:
        if self.lines[0] < 1 or self.lines[0] > self.lines[1]:
            raise ValueError("`lines` must be [first, last] with 1 <= first <= last")
        return self


class Typography(_Strict):
    profile: Literal["en", "fr"] | None = Field(default=None, description="Defaults from meta.language.")


class Illustrations(_Strict):
    captions: Literal["keep", "drop"] = "keep"


class Cover(_Strict):
    mode: Literal["image", "text"] = "text"
    file: str | None = Field(default=None, description="Image path, relative to the book folder.")
    artwork_title: str | None = None
    artist: str | None = None
    licence: str | None = None
    source_url: str | None = None
    crop: list[float] | None = Field(
        default=None,
        description="Part of the image to keep, as fractions [left, top, right, bottom] (0 to 1); "
        "for example the illustration on a scanned book page.",
    )
    layout: Literal["band", "full"] = Field(
        default="band",
        description="band: the image above a title band; full: the image alone, for artworks that already show the title.",
    )

    @model_validator(mode="after")
    def _crop_box(self) -> Cover:
        if self.crop is not None:
            if len(self.crop) != 4 or not all(0 <= v <= 1 for v in self.crop):
                raise ValueError("crop must be four fractions between 0 and 1: [left, top, right, bottom]")
            left, top, right, bottom = self.crop
            if right - left < 0.1 or bottom - top < 0.1:
                raise ValueError("crop must keep at least a tenth of the width and height (left < right, top < bottom)")
        return self


class BookConfig(_Strict):
    version: Literal[1] = SCHEMA_VERSION
    source: SourceRef
    meta: Meta
    body: Body
    structure: Structure = Field(default_factory=Structure)
    drop: list[Drop] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)
    typography: Typography = Field(default_factory=Typography)
    illustrations: Illustrations = Field(default_factory=Illustrations)
    cover: Cover = Field(default_factory=Cover)

    @property
    def typography_profile(self) -> str:
        if self.typography.profile:
            return self.typography.profile
        return "fr" if self.meta.language.lower().startswith("fr") else "en"

    def to_yaml_data(self) -> dict[str, Any]:
        """Plain data for writing book.yaml, with the implicit work folded back."""
        data = self.model_dump(mode="json", exclude_defaults=True)
        data["source"] = self.source.model_dump(mode="json")
        works = self.structure.works
        structure = data.get("structure", {})
        if len(works) == 1 and works[0].implicit:
            structure.pop("works", None)
            work = works[0]
            if work.parts:
                structure["parts"] = [p.model_dump(mode="json", exclude_defaults=True) for p in work.parts]
            if work.chapters:
                structure["chapters"] = [c.model_dump(mode="json", exclude_defaults=True) for c in work.chapters]
        if structure:
            data["structure"] = structure
        else:
            data.pop("structure", None)
        return data


# --------------------------------------------------------------------------- loading


def _issues_from_validation(error: ValidationError) -> list[ConfigIssue]:
    issues = []
    for err in error.errors():
        path = ".".join(str(p) for p in err["loc"])
        issues.append(ConfigIssue(path, err["msg"]))
    return issues


def parse_config(data: Any) -> BookConfig:
    """Validate plain data against the schema; raise ConfigError listing every problem."""
    if not isinstance(data, dict):
        raise ConfigError([ConfigIssue("", "book.yaml must be a mapping")])
    try:
        return BookConfig.model_validate(data)
    except ValidationError as error:
        raise ConfigError(_issues_from_validation(error)) from None


def parse_config_text(text: str) -> BookConfig:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError([ConfigIssue("", f"not valid YAML: {error}")]) from None
    return parse_config(data)


class _Dumper(yaml.SafeDumper):
    """Line ranges such as `lines: [34, 57]` and crop boxes stay on one line."""


def _represent_list(dumper: yaml.SafeDumper, data: list) -> yaml.Node:
    flow = len(data) <= 4 and all(isinstance(item, int | float) and not isinstance(item, bool) for item in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow)


_Dumper.add_representer(list, _represent_list)


def dump_config(config: BookConfig, header: str = "") -> str:
    comment = "".join(f"# {line}\n".replace("# \n", "#\n") for line in header.splitlines())
    body = yaml.dump(config.to_yaml_data(), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
    return comment + body


def json_schema() -> dict[str, Any]:
    return BookConfig.model_json_schema()


# --------------------------------------------------------------------------- tree walk


@dataclass(frozen=True)
class NodeRef:
    """A heading node in reading order, with a readable path for messages."""

    path: str
    level: Literal["section", "work", "part", "chapter"]
    line: int
    heading_lines: int
    node: Any

    def describe(self) -> str:
        return f"{self.path} (line {self.line})"


def iter_nodes(structure: Structure) -> Iterator[NodeRef]:
    """Every node that has a heading line, in reading order."""
    implicit = len(structure.works) == 1 and structure.works[0].implicit
    for i, sec in enumerate(structure.front):
        yield NodeRef(f"structure.front[{i}]", "section", sec.line, sec.heading_lines, sec)
    for w, work in enumerate(structure.works):
        wpath = "structure" if implicit else f"structure.works[{w}]"
        if work.line is not None:
            yield NodeRef(wpath, "work", work.line, work.heading_lines, work)
        for p, part in enumerate(work.parts):
            ppath = f"{wpath}.parts[{p}]"
            yield NodeRef(ppath, "part", part.line, part.heading_lines, part)
            for c, chap in enumerate(part.chapters):
                yield NodeRef(f"{ppath}.chapters[{c}]", "chapter", chap.line, chap.heading_lines, chap)
        for c, chap in enumerate(work.chapters):
            yield NodeRef(f"{wpath}.chapters[{c}]", "chapter", chap.line, chap.heading_lines, chap)
    for i, sec in enumerate(structure.back):
        yield NodeRef(f"structure.back[{i}]", "section", sec.line, sec.heading_lines, sec)


# --------------------------------------------------------------------------- source checks


def heading_line_numbers(source: Source, ref: NodeRef) -> list[int]:
    """The source lines forming a node's heading: `heading_lines` non-blank lines from `line`."""
    found: list[int] = []
    n = ref.line
    while len(found) < ref.heading_lines and n <= source.line_count:
        if source.line(n).strip():
            found.append(n)
        n += 1
    return found


def check_pattern(pattern: str, lines: list[tuple[int, str]]) -> tuple[list[int], str | None]:
    """Compile and run a pattern safely. Return (matching line numbers, problem or None)."""
    if len(pattern) > MAX_PATTERN_LENGTH:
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

    issues: list[ConfigIssue] = []
    total = source.line_count
    start, end = config.body.start, config.body.end
    if end > total:
        issues.append(ConfigIssue("body.end", f"line {end} is beyond the source ({total} lines)"))
        end = total

    def in_body(path: str, line: int) -> bool:
        if line > total:
            issues.append(ConfigIssue(path, f"line {line} is beyond the source ({total} lines)"))
            return False
        if not start <= line <= end:
            issues.append(ConfigIssue(path, f"line {line} is outside the body ({start}-{end})"))
            return False
        return True

    previous: NodeRef | None = None
    for ref in iter_nodes(config.structure):
        if not in_body(ref.path, ref.line):
            continue
        if previous is not None and ref.line <= previous.line:
            issues.append(
                ConfigIssue(
                    ref.path,
                    f"starts on line {ref.line}, not after {previous.describe()}; nodes must be in reading order",
                )
            )
        elif previous is not None:
            heading = heading_line_numbers(source, previous)
            if heading and heading[-1] >= ref.line:
                issues.append(
                    ConfigIssue(previous.path, f"heading_lines run into {ref.describe()}")
                )
        if not source.line(ref.line).strip():
            issues.append(ConfigIssue(ref.path, f"line {ref.line} is blank; point to the heading text"))
        previous = ref

    for i, drop in enumerate(config.drop):
        path = f"drop[{i}]"
        if drop.lines is not None:
            for n in drop.lines:
                if n > total:
                    issues.append(ConfigIssue(path, f"line {n} is beyond the source ({total} lines)"))
        else:
            first, last = drop.within or (start, end)
            last = min(last, total)
            scope = [(n, source.line(n)) for n in range(first, last + 1)]
            matches, problem = check_pattern(drop.pattern or "", scope)
            if problem:
                issues.append(ConfigIssue(f"{path}.pattern", f"{drop.pattern!r}: {problem}"))
            elif not matches:
                issues.append(ConfigIssue(f"{path}.pattern", f"{drop.pattern!r} is unused: it matches no line of the body"))

    previous_block: tuple[int, int] | None = None
    for i, block in sorted(enumerate(config.blocks), key=lambda item: item[1].lines):
        a, b = block.lines
        for n in (a, b):
            in_body(f"blocks[{i}]", n)
        if previous_block and a <= previous_block[1]:
            issues.append(ConfigIssue(f"blocks[{i}]", f"lines {a}-{b} overlap another block"))
        previous_block = block.lines

    if issues:
        raise ConfigError(issues)


def load_book_config(book_dir: Path) -> tuple[BookConfig, Source]:
    """Load books/<slug>/book.yaml and its source, with every check applied."""
    config = parse_config_text((book_dir / "book.yaml").read_text(encoding="utf-8"))
    source = Source.read(book_dir / config.source.file)
    validate_against_source(config, source)
    return config, source
