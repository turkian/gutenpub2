"""Command-line interface: `gutenpub init` and `gutenpub build`."""

from __future__ import annotations

from pathlib import Path

import typer

app = typer.Typer(
    help="Turn a Project Gutenberg .txt file into a clean EPUB 3.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Turn a Project Gutenberg .txt file into a clean EPUB 3."""
    from gutenpub.env import load_env

    load_env()


def _draft(
    source: Path,
    books_dir: Path,
    *,
    force: bool,
    llm: bool,
    cover: bool,
    max_iterations: int,
    model: str | None,
    check: bool,
    refresh_rules: bool = False,
) -> tuple[Path, str]:
    """Run init and print its summary; return the book folder and the verdict."""
    from gutenpub.init import InitError, init_book, llm_available

    try:
        result = init_book(
            source,
            books_dir,
            force=force,
            use_llm=llm and llm_available(),
            epubcheck=check,
            max_iterations=max_iterations,
            model=model,
            cover=cover,
            refresh_rules=refresh_rules,
        )
    except InitError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=2) from None
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)
    typer.echo(f"Wrote {result.book_dir / 'book.yaml'}")
    for line in result.summary:
        typer.echo(f"  {line}")
    stats = result.gates.stats
    if stats:
        typer.echo(
            f"  {stats.get('chapters', 0)} chapter(s), {stats.get('paragraphs', 0)} paragraph(s), "
            f"{stats.get('removals', 0)} removal(s)"
        )
    draft_notes = [] if result.llm_used else result.analysis.notes  # out of date once Claude reviewed
    for note in [*draft_notes, *result.remaining]:
        typer.echo(f"  review: {note}")
    typer.echo(result.verdict)
    return result.book_dir, result.verdict


def _build(book_dir: Path, build_dir: Path, check: bool) -> Path:
    """Run build and print its report; exit non-zero on errors. Returns the EPUB path."""
    from gutenpub.build import build_book
    from gutenpub.config import ConfigError

    if not (book_dir / "book.yaml").is_file():
        typer.echo(f"error: {book_dir / 'book.yaml'} not found; run `gutenpub init` first", err=True)
        raise typer.Exit(code=2)
    try:
        report = build_book(book_dir, build_dir, check=check)
    except ConfigError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=2) from None
    for line in report.lines():
        typer.echo(line)
    if not report.valid:
        typer.echo("error: EPUBCheck reported errors", err=True)
        raise typer.Exit(code=1)
    if report.contents:
        typer.echo(
            f"NOT READY: {report.epub} was written, but its contents would read out of order "
            "(see the contents check above). Fix book.yaml and build again.",
            err=True,
        )
        raise typer.Exit(code=3)
    if report.faults:
        typer.echo(
            f"NOT READY: {report.epub} was written, but it fails the best-practices audit (see above).",
            err=True,
        )
        raise typer.Exit(code=3)
    return report.epub


FORCE = typer.Option(False, "--force", help="Draft book.yaml again even if it exists (hand edits are lost).")
BOOKS = typer.Option(Path("books"), "--books-dir", help="Folder holding the books.")
LLM = typer.Option(
    True, "--llm/--no-llm", help="Refine the draft and choose the cover with Claude (needs credentials)."
)
COVER = typer.Option(
    True, "--cover/--no-cover", help="Search Wikimedia Commons and the Met for a cover image."
)
ITERATIONS = typer.Option(5, "--max-iterations", min=1, help="LLM loop iterations at most.")
MODEL = typer.Option(None, "--model", help="Claude model (default: $GUTENPUB_MODEL or claude-opus-5-5).")
REFRESH_RULES = typer.Option(
    False,
    "--refresh-rules",
    help="With --force: use the library's current built-in rules, not those recorded in book.yaml.",
)


@app.command()
def init(
    source: Path = typer.Argument(..., help="Path to the downloaded Gutenberg .txt file."),
    force: bool = FORCE,
    books_dir: Path = BOOKS,
    llm: bool = LLM,
    cover: bool = COVER,
    max_iterations: int = ITERATIONS,
    model: str = MODEL,
    check: bool = typer.Option(True, "--check/--no-check", help="Run EPUBCheck in the gates."),
    refresh_rules: bool = REFRESH_RULES,
) -> None:
    """Analyse a Gutenberg text and draft books/<slug>/book.yaml, with its cover (network allowed)."""
    book_dir, verdict = _draft(
        source,
        books_dir,
        force=force,
        llm=llm,
        cover=cover,
        max_iterations=max_iterations,
        model=model,
        check=check,
        refresh_rules=refresh_rules,
    )
    typer.echo(f"Next: review book.yaml, then `gutenpub build {book_dir.name}`")
    if verdict.startswith("NOT READY"):
        raise typer.Exit(code=3)


@app.command()
def make(
    source: Path = typer.Argument(..., help="Path to the downloaded Gutenberg .txt file."),
    force: bool = FORCE,
    books_dir: Path = BOOKS,
    build_dir: Path = typer.Option(Path("build"), "--build-dir", help="Output folder."),
    llm: bool = LLM,
    cover: bool = COVER,
    max_iterations: int = ITERATIONS,
    model: str = MODEL,
    check: bool = typer.Option(True, "--check/--no-check", help="Validate with EPUBCheck."),
    refresh_rules: bool = REFRESH_RULES,
) -> None:
    """One step from a Gutenberg .txt to a validated EPUB: init (if needed), then build."""
    from gutenpub.init import InitError, book_dir_for

    try:
        book_dir = book_dir_for(source, books_dir)
    except InitError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=2) from None
    verdict = None
    if (book_dir / "book.yaml").is_file() and not force:
        typer.echo(f"Using the existing {book_dir / 'book.yaml'} (hand edits kept; --force drafts it again)")
    else:
        book_dir, verdict = _draft(
            source,
            books_dir,
            force=force,
            llm=llm,
            cover=cover,
            max_iterations=max_iterations,
            model=model,
            check=check,
            refresh_rules=refresh_rules,
        )
    epub = _build(book_dir, build_dir, check)
    if verdict is None or verdict.startswith("READY"):
        typer.echo(f"Done: {epub}")
    else:
        typer.echo(f"Built {epub}, but {verdict}")
        if verdict.startswith("NOT READY"):
            raise typer.Exit(code=3)


@app.command()
def schema() -> None:
    """Print the JSON Schema of book.yaml."""
    import json

    from gutenpub.config import json_schema

    typer.echo(json.dumps(json_schema(), indent=2, ensure_ascii=False))


@app.command()
def cover(
    slug: str = typer.Argument(..., help="Book folder name under books/."),
    books_dir: Path = BOOKS,
    llm: bool = LLM,
    model: str = MODEL,
) -> None:
    """Search and choose the cover again, and update `cover:` in books/<slug>/book.yaml (network)."""
    from gutenpub.config import ConfigError, dump_config
    from gutenpub.coversearch import find_cover
    from gutenpub.init import llm_available
    from gutenpub.validation import load_book_config

    book_dir = books_dir / slug
    path = book_dir / "book.yaml"
    if not path.is_file():
        typer.echo(f"error: {path} not found; run `gutenpub init` first", err=True)
        raise typer.Exit(code=2)
    try:
        config, _ = load_book_config(book_dir)
    except ConfigError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=2) from None
    client = None
    if llm and llm_available():
        from gutenpub.llm import AnthropicClient

        client = AnthropicClient(model=model)
    chosen, log = find_cover(config, book_dir, client=client)
    for line in log:
        typer.echo(f"  cover: {line}")
    header = [
        line[2:] if line.startswith("# ") else line[1:]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("#")
    ]
    path.write_text(
        dump_config(config.model_copy(update={"cover": chosen}), "\n".join(header)), encoding="utf-8"
    )
    typer.echo(
        f"Updated cover in {path}: " + (chosen.file or "text-only") + f" (then `gutenpub build {slug}`)"
    )


@app.command()
def build(
    slug: str = typer.Argument(..., help="Book folder name under books/."),
    books_dir: Path = BOOKS,
    build_dir: Path = typer.Option(Path("build"), "--build-dir", help="Output folder."),
    check: bool = typer.Option(True, "--check/--no-check", help="Validate the EPUB with EPUBCheck."),
) -> None:
    """Build the EPUB from books/<slug>/ (offline)."""
    _build(books_dir / slug, build_dir, check)
