"""`gutenpub init`: create books/<slug>/ and draft book.yaml (heuristics, then the LLM loop)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from gutenpub.analyse import Analysis, analyse, draft_config, slugify
from gutenpub.config import BookConfig, dump_config
from gutenpub.gates import GateReport, run_gates
from gutenpub.source import Source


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
            return (f"NOT READY: gutenpub made a faulty EPUB ({len(faults)} package fault(s), e.g. "
                    f"{faults[0].message}); this is a gutenpub bug, not a book.yaml problem.")
        errors = self.gates.book_errors
        if errors:
            kinds = ", ".join(sorted({e.code for e in errors}))
            return (f"NOT READY: {len(errors)} error(s) left ({kinds}); "
                    + ("Claude could not fix them" if self.llm_used else "the heuristics could not fix them")
                    + ". See the review notes in book.yaml.")
        if not self.llm_used:
            return "NOT REVIEWED: heuristics only, no LLM review; check the contents before reading."
        if self.remaining:
            return (f"REVIEW NEEDED: {len(self.remaining)} issue(s) or hint(s) left open by Claude's review; "
                    "see book.yaml.")
        if self.dismissed:
            return (f"READY: reviewed by Claude, no issues left ({len(self.dismissed)} warning(s) dismissed "
                    "with a reason; see book.yaml).")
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
    from gutenpub.analyse import parse_header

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


def init_book(
    source_path: Path,
    books_dir: Path,
    *,
    force: bool = False,
    use_llm: bool | None = None,
    epubcheck: bool = True,
    max_iterations: int = 5,
    client=None,
    model: str | None = None,
    cover: bool = True,
    http=None,
) -> InitResult:
    book_dir, source = prepare_workspace(source_path, books_dir, force)
    analysis = analyse(source)
    config = draft_config(analysis)
    warnings: list[str] = []
    use_llm = (llm_available() or client is not None) if use_llm is None else use_llm

    if use_llm:
        from gutenpub.loop import run_loop

        if client is None:
            from gutenpub.llm import AnthropicClient

            client = AnthropicClient(model=model)

        outcome = run_loop(book_dir, source, analysis, config, client=client, epubcheck=epubcheck,
                           max_iterations=max_iterations)
        config, gates, remaining, summary = outcome.config, outcome.gates, outcome.remaining, outcome.summary
        dismissed, claude_notes, answers = outcome.dismissed, outcome.notes, outcome.answers
        remaining = [*remaining, *(f"hint the review did not answer: {h}" for h in outcome.unanswered)]
        if outcome.stop_reason == "llm_error":
            errors = [r for r in remaining if "llm_error" in r]
            warnings.append(f"LLM loop failed, see the review notes: {errors[0] if errors else 'unknown error'}")
            if outcome.usage.calls == 0:
                use_llm = False  # nothing came from the LLM: say the draft is heuristic only
    else:
        warnings.append("LLM loop skipped (no credentials: run `ant auth login` or set ANTHROPIC_API_KEY; "
                        "or --no-llm): book.yaml is a heuristic-only draft")
        gates = run_gates(config, source, analysis=analysis, epubcheck=epubcheck)
        dismissed, claude_notes, answers = [], [], []
        remaining = [str(i) for i in gates.issues] + [f"hint: {h}" for h in gates.hints]
        summary = ["heuristic draft only"]

    if cover:
        from gutenpub.coversearch import find_cover

        chosen, log = find_cover(config, book_dir, client=client if use_llm else None, http=http)
        config = config.model_copy(update={"cover": chosen})
        summary = [*summary, *(f"cover: {line}" for line in log)]

    result = InitResult(book_dir, config, analysis, gates, use_llm, warnings, remaining, summary, dismissed)
    comment = [
        f"Status: {result.verdict}",
        f"book.yaml for {config.meta.title!r}, drafted by `gutenpub init`"
        + (" (heuristics + LLM loop)." if use_llm else " (heuristics only)."),
        "Review it, edit it, then run: gutenpub build " + book_dir.name,
        "Format: docs/book-yaml.md. Line numbers refer to book.txt.",
        "",
        *summary,
    ]
    # The analysis notes describe the heuristic draft: once Claude has reviewed the book they
    # are out of date (the gates and the review checked the final book.yaml instead).
    notes = [*([] if use_llm else analysis.notes), *remaining]
    notes += [f"gutenpub fault (not fixable in book.yaml): {f}" for f in gates.pipeline_faults if str(f) not in notes]
    if notes:
        comment += ["", "To review:"] + [f"- {n}" for n in notes]
    if dismissed:
        comment += ["", "Warnings Claude dismissed, with the reason:"] + [f"- {d}" for d in dismissed]
    if answers:
        comment += ["", "Review answers to the hints and open questions:"] + [f"- {a}" for a in answers]
    if claude_notes:
        comment += ["", "Claude's notes:"] + [f"- {n}" for n in claude_notes]
    write_book_yaml(book_dir, config, comment)
    return result
