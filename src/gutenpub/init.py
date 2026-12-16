"""`gutenpub init`: create books/<slug>/ and draft book.yaml (heuristics, then the LLM loop)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from gutenpub.analyse import Analysis, analyse, draft_config
from gutenpub.config import BookConfig, dump_config
from gutenpub.coversearch import find_cover
from gutenpub.coversources import Http
from gutenpub.gates import GateReport, run_gates
from gutenpub.gutenberg import parse_header
from gutenpub.llm import AnthropicClient, Client
from gutenpub.loop import LoopOutcome, run_loop
from gutenpub.source import Source
from gutenpub.text import slugify


class InitError(Exception):
    pass


@dataclass
class InitResult:
    book_dir: Path
    config: BookConfig
    analysis: Analysis
    gates: GateReport
    llm_used: bool
    warnings: list[str] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        """One line for the end of a run: is the book ready, and on whose word?"""
        faults = [f for f in self.gates.pipeline_faults if f.severity == "error"]
        if faults:
            return (
                f"NOT READY: gutenpub made a faulty EPUB ({len(faults)} package fault(s), e.g. "
                f"{faults[0].message}); this is a gutenpub bug, not a book.yaml problem."
            )
        errors = self.gates.book_errors
        if errors:
            kinds = ", ".join(sorted({e.code for e in errors}))
            return (
                f"NOT READY: {len(errors)} error(s) left ({kinds}); "
                + ("Claude could not fix them" if self.llm_used else "the heuristics could not fix them")
                + ". See the review notes in book.yaml."
            )
        if not self.llm_used:
            return "NOT REVIEWED: heuristics only, no LLM review; check the contents before reading."
        if self.remaining:
            return (
                f"REVIEW NEEDED: {len(self.remaining)} issue(s) or hint(s) left open by Claude's review; "
                "see book.yaml."
            )
        if self.dismissed:
            return (
                f"READY: reviewed by Claude, no issues left ({len(self.dismissed)} warning(s) dismissed "
                "with a reason; see book.yaml)."
            )
        return "READY: reviewed by Claude, no issues left."


def book_dir_for(source_path: Path, books_dir: Path) -> Path:
    """books/<slug>/ for a Gutenberg text, the slug coming from its title."""
    if not source_path.is_file():
        raise InitError(f"{source_path} not found")
    return books_dir / slugify(analyse_title(Source.read(source_path)) or source_path.stem)


def prepare_workspace(source_path: Path, books_dir: Path, force: bool) -> tuple[Path, Source]:
    """books/<slug>/book.txt (a byte copy of the source). Refuses to overwrite book.yaml unless forced."""
    book_dir = book_dir_for(source_path, books_dir)
    if (book_dir / "book.yaml").exists() and not force:
        raise InitError(f"{book_dir / 'book.yaml'} already exists; use --force to draft it again")
    book_dir.mkdir(parents=True, exist_ok=True)
    target = book_dir / "book.txt"
    if source_path.resolve() != target.resolve():
        shutil.copyfile(source_path, target)
    return book_dir, Source.read(target)


def analyse_title(source: Source) -> str | None:
    return parse_header(source).title


def header_comment(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def write_book_yaml(book_dir: Path, config: BookConfig, comment: list[str]) -> None:
    (book_dir / "book.yaml").write_text(dump_config(config, header_comment(comment)), encoding="utf-8")


def llm_available() -> bool:
    """True when the Anthropic SDK can find credentials: a key, a token, or an `ant auth login` profile."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (config_home / "anthropic").is_dir()


@dataclass
class _Refined:
    """What the LLM loop (or the heuristics alone) made of the draft."""

    config: BookConfig
    gates: GateReport
    llm_used: bool
    remaining: list[str]
    summary: list[str]
    dismissed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # Claude's notes
    answers: list[str] = field(default_factory=list)  # the review's answers to hints and questions
    warnings: list[str] = field(default_factory=list)  # for the user, on the command line


def _from_loop(outcome: LoopOutcome) -> _Refined:
    """What the LLM loop left: its config, open items and notes, and a warning if it failed."""
    remaining = [*outcome.remaining, *(f"hint the review did not answer: {h}" for h in outcome.unanswered)]
    llm_used = True
    warnings = []
    if outcome.stop_reason == "llm_error":
        errors = [r for r in remaining if "llm_error" in r]
        warnings.append(f"LLM loop failed, see the review notes: {errors[0] if errors else 'unknown error'}")
        llm_used = outcome.usage.calls > 0  # nothing came from the LLM: the draft is heuristic only
    return _Refined(
        config=outcome.config,
        gates=outcome.gates,
        llm_used=llm_used,
        remaining=remaining,
        summary=outcome.summary,
        dismissed=outcome.dismissed,
        notes=outcome.notes,
        answers=outcome.answers,
        warnings=warnings,
    )


def _heuristics_only(source: Source, analysis: Analysis, draft: BookConfig, *, epubcheck: bool) -> _Refined:
    gates = run_gates(draft, source, analysis=analysis, epubcheck=epubcheck)
    return _Refined(
        config=draft,
        gates=gates,
        llm_used=False,
        remaining=[str(i) for i in gates.issues] + [f"hint: {h}" for h in gates.hints],
        summary=["heuristic draft only"],
        warnings=[
            (
                "LLM loop skipped (no credentials: run `ant auth login` or set ANTHROPIC_API_KEY; "
                "or --no-llm): book.yaml is a heuristic-only draft"
            )
        ],
    )


def _comment(result: InitResult, refined: _Refined, analysis: Analysis) -> list[str]:
    """The comment block at the top of book.yaml: status, how to go on, and what to review."""
    config, book_dir = result.config, result.book_dir
    comment = [
        f"Status: {result.verdict}",
        f"book.yaml for {config.meta.title!r}, drafted by `gutenpub init`"
        + (" (heuristics + LLM loop)." if result.llm_used else " (heuristics only)."),
        "Review it, edit it, then run: gutenpub build " + book_dir.name,
        "Format: docs/book-yaml.md. Line numbers refer to book.txt.",
        "",
        *result.summary,
    ]
    # The analysis notes describe the heuristic draft: once Claude has reviewed the book they
    # are out of date (the gates and the review checked the final book.yaml instead).
    notes = [*([] if result.llm_used else analysis.notes), *result.remaining]
    notes += [
        f"gutenpub fault (not fixable in book.yaml): {f}"
        for f in result.gates.pipeline_faults
        if str(f) not in notes
    ]
    for title, items in (
        ("To review:", notes),
        ("Warnings Claude dismissed, with the reason:", result.dismissed),
        ("Review answers to the hints and open questions:", refined.answers),
        ("Claude's notes:", refined.notes),
    ):
        if items:
            comment += ["", title, *(f"- {item}" for item in items)]
    return comment


def init_book(  # noqa: PLR0913 -- keyword-only options, one per command-line flag
    source_path: Path,
    books_dir: Path,
    *,
    force: bool = False,
    use_llm: bool | None = None,
    epubcheck: bool = True,
    max_iterations: int = 5,
    client: Client | None = None,
    model: str | None = None,
    cover: bool = True,
    http: Http | None = None,
) -> InitResult:
    """Create books/<slug>/, draft book.yaml (refined by the LLM loop when allowed) and choose a cover."""
    book_dir, source = prepare_workspace(source_path, books_dir, force)
    analysis = analyse(source)
    draft = draft_config(analysis)
    if use_llm is None:
        use_llm = llm_available() or client is not None
    if use_llm:
        client = client or AnthropicClient(model=model)  # also picks the cover below
        outcome = run_loop(
            book_dir,
            source,
            analysis,
            draft,
            client=client,
            epubcheck=epubcheck,
            max_iterations=max_iterations,
        )
        refined = _from_loop(outcome)
    else:
        refined = _heuristics_only(source, analysis, draft, epubcheck=epubcheck)

    config, summary = refined.config, refined.summary
    if cover:
        chosen, log = find_cover(config, book_dir, client=client if refined.llm_used else None, http=http)
        config = config.model_copy(update={"cover": chosen})
        summary = [*summary, *(f"cover: {line}" for line in log)]

    result = InitResult(
        book_dir=book_dir,
        config=config,
        analysis=analysis,
        gates=refined.gates,
        llm_used=refined.llm_used,
        warnings=refined.warnings,
        remaining=refined.remaining,
        summary=summary,
        dismissed=refined.dismissed,
    )
    write_book_yaml(book_dir, config, _comment(result, refined, analysis))
    return result
