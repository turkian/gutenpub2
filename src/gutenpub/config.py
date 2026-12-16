"""The book.yaml format: schema, parsing and writing.

book.yaml is the only artifact the LLM may change, so it is handled as untrusted
input: unknown keys are rejected, every problem is reported with its path, file paths
must stay inside the book folder, and the checks that need the source text (line bounds,
order, hash, regex safety) run when the config is bound to its source (validation.py).

Structure is a tree: works > parts > chapters, plus front and back matter. Any level
may be left out. `chapters:` or `parts:` at the top of `structure` are shorthand for
one implicit (untitled) work; the loader fills that work in.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from gutenpub.rules import LIBRARY_IDS, BlockKind, Rule, Rules

SCHEMA_VERSION: Literal[1] = 1
MIN_CROP_SHARE = 0.1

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


def _inside_book_folder(value: str) -> str:
    """A path relative to the book folder that cannot leave it (no absolute path, drive or `..`)."""
    windows = PureWindowsPath(value)
    if not value.strip() or PurePosixPath(value).is_absolute() or windows.drive or windows.root:
        raise ValueError("must be a path relative to the book folder")
    if ".." in PurePosixPath(value.replace("\\", "/")).parts:
        raise ValueError("must stay inside the book folder (no `..`)")
    return value


BookPath = Annotated[str, AfterValidator(_inside_book_folder)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(_Strict):
    file: BookPath = "book.txt"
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
    rule: str | None = Field(default=None, description="Id of the rule that found this heading, if any.")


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
    rule: str | None = Field(default=None, description="Id of the rule that found these lines, if any.")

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
    rule: str | None = Field(default=None, description="Id of the rule that found these lines, if any.")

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
    file: BookPath | None = Field(default=None, description="Image path, relative to the book folder.")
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
        description="band: the image above a title band; full: the image alone, "
        "for artworks that already show the title.",
    )

    @model_validator(mode="after")
    def _crop_box(self) -> Cover:
        if self.crop is not None:
            if len(self.crop) != 4 or not all(0 <= v <= 1 for v in self.crop):
                raise ValueError("crop must be four fractions between 0 and 1: [left, top, right, bottom]")
            left, top, right, bottom = self.crop
            if right - left < MIN_CROP_SHARE or bottom - top < MIN_CROP_SHARE:
                raise ValueError(
                    "crop must keep at least a tenth of the width and height (left < right, top < bottom)"
                )
        return self


class BookConfig(_Strict):
    version: Literal[1] = SCHEMA_VERSION
    source: SourceRef
    meta: Meta
    body: Body
    structure: Structure = Field(default_factory=Structure)
    drop: list[Drop] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)
    rules: Rules | None = Field(default=None, description="The book's line rules, recorded by init.")
    typography: Typography = Field(default_factory=Typography)
    illustrations: Illustrations = Field(default_factory=Illustrations)
    cover: Cover = Field(default_factory=Cover)

    @model_validator(mode="after")
    def _rule_references(self) -> BookConfig:
        """Each `rule` provenance names a rule of the book (or of the library, which fills the gaps)."""
        known = set(LIBRARY_IDS) | {item.id for item in (self.rules.items if self.rules else [])}
        refs = [
            (ref.path, ref.node.rule) for ref in iter_nodes(self.structure) if not isinstance(ref.node, Work)
        ]
        refs += [(f"drop[{i}]", d.rule) for i, d in enumerate(self.drop)]
        refs += [(f"blocks[{i}]", b.rule) for i, b in enumerate(self.blocks)]
        missing = [
            f"{path}: rule {rule!r} is not in `rules`" for path, rule in refs if rule and rule not in known
        ]
        if missing:
            raise ValueError("; ".join(missing))
        return self

    def book_rules(self) -> list[Rule]:
        """The rules recorded in this book.yaml (none: the library alone applies)."""
        return self.rules.to_rules() if self.rules else []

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
                structure["chapters"] = [
                    c.model_dump(mode="json", exclude_defaults=True) for c in work.chapters
                ]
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
    """Parse YAML text and validate it; raise ConfigError listing every problem."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError([ConfigIssue("", f"not valid YAML: {error}")]) from None
    return parse_config(data)


class _Dumper(yaml.SafeDumper):
    """Line ranges such as `lines: [34, 57]` and crop boxes stay on one line."""


def _represent_list(dumper: yaml.SafeDumper, data: list[Any]) -> yaml.Node:
    flow = len(data) <= 4 and all(
        isinstance(item, int | float) and not isinstance(item, bool) for item in data
    )
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow)


_Dumper.add_representer(list, _represent_list)


def dump_config(config: BookConfig, header: str = "") -> str:
    """book.yaml text, with `header` as a comment block above it."""
    comment = "".join(f"# {line}\n".replace("# \n", "#\n") for line in header.splitlines())
    body = yaml.dump(config.to_yaml_data(), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
    return comment + body


def json_schema() -> dict[str, Any]:
    """The JSON Schema of book.yaml, given to the LLM and printed by `gutenpub schema`."""
    return BookConfig.model_json_schema()


# --------------------------------------------------------------------------- tree walk


@dataclass(frozen=True)
class NodeRef:
    """A heading node in reading order, with a readable path for messages."""

    path: str
    level: Literal["section", "work", "part", "chapter"]
    line: int
    heading_lines: int
    node: Section | Work | Part | Chapter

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
