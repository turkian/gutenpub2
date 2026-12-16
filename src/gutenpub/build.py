"""`gutenpub build`: offline and deterministic, books/<slug>/ -> build/<slug>/{html/, <slug>.epub}."""

from __future__ import annotations

import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from gutenpub.audit import audit_content, audit_package
from gutenpub.blocks import Removal, TextIssue
from gutenpub.cleanup import clean_book
from gutenpub.config import load_book_config
from gutenpub.cover import check_cover_credit, make_cover
from gutenpub.epub import build_time, epub_files, write_epub, write_preview
from gutenpub.epubcheck import CheckResult, run_epubcheck
from gutenpub.gates import GateIssue, check_numbering
from gutenpub.html import render_book


# Where Project Gutenberg's own text is shown instead of the body (design D16), by page id.
MOVED_TO = {
    "gutenberg": "Project Gutenberg page, after the cover",
    "licence": "Project Gutenberg License, at the end",
}


@dataclass
class BuildReport:
    slug: str
    epub: Path
    preview: Path
    text_issues: list[TextIssue]
    removals: list[Removal]
    check: CheckResult | None
    size: int
    notes: list[str] = field(default_factory=list)
    contents: list[GateIssue] = field(default_factory=list)
    audit: list[GateIssue] = field(default_factory=list)  # best-practices audit of the EPUB and its text
    hints: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.check is None or self.check.ok or not self.check.available

    @property
    def faults(self) -> list[GateIssue]:
        return [i for i in self.audit if i.severity == "error"]

    @property
    def ok(self) -> bool:
        return self.valid and not self.contents and not self.faults

    def lines(self) -> list[str]:
        out = [f"Built {self.epub} ({self.size / 1_000_000:.2f} MB), preview in {self.preview}/index.html"]
        out += [f"note: {n}" for n in self.notes]
        out.append(f"contents check: {len(self.contents)} error(s)")
        out += [f"  error: {issue.message}" for issue in self.contents]
        warnings = len(self.audit) - len(self.faults)
        out.append(f"best-practices audit: {len(self.faults)} error(s), {warnings} warning(s), "
                   f"{len(self.hints)} hint(s)")
        out += [f"  {issue}" for issue in self.audit]
        out += [f"  hint: {hint}" for hint in self.hints]
        out.append(f"visible-text check: {len(self.text_issues)} warning(s)")
        out += [f"  warning: {issue}" for issue in self.text_issues]
        moved = [r for r in self.removals if r.moved_to]
        if moved:
            out.append(f"moved to pages of their own: {len(moved)} passage(s)")
            out += [f"  {r.describe()} -> {MOVED_TO.get(r.moved_to, r.moved_to)}" for r in moved]
        removed = [r for r in self.removals if not r.moved_to]
        out.append(f"removals: {len(removed)} passage(s), {sum(r.count for r in removed)} non-blank line(s)")
        out += [f"  {r.describe()}" for r in removed]
        if self.check is None:
            out.append("epubcheck: skipped")
        elif not self.check.available:
            out.append(f"epubcheck: not run ({'; '.join(self.check.messages)})")
        else:
            out.append(
                f"epubcheck: {self.check.errors} error(s), {self.check.fatals} fatal, {self.check.warnings} warning(s)"
            )
            out += [f"  {m}" for m in self.check.messages]
        return out


def build_book(book_dir: Path, build_root: Path, *, check: bool = True, modified: datetime | None = None) -> BuildReport:
    """Build one book. Raises ConfigError when book.yaml, its source or its cover credit is invalid."""
    slug = book_dir.name
    config, source = load_book_config(book_dir)
    check_cover_credit(config)
    content = clean_book(config, source)
    cover_jpeg, note = make_cover(config, book_dir)

    out_dir = build_root / slug
    preview_dir = out_dir / "html"
    if preview_dir.exists():
        shutil.rmtree(preview_dir)
    preview = render_book(config, content, lambda page: f"{page}.html", "images/cover.jpg")
    write_preview(preview_dir, config.meta, preview, cover_jpeg)

    rendered = render_book(config, content, lambda page: f"{page}.xhtml", "../images/cover.jpg")
    epub_path = out_dir / f"{slug}.epub"
    write_epub(epub_path, epub_files(config.meta, rendered, cover_jpeg, modified or build_time()))

    with zipfile.ZipFile(epub_path) as archive:
        package = audit_package({name: archive.read(name) for name in archive.namelist()})
    book = audit_content(content, source)

    return BuildReport(
        slug=slug,
        epub=epub_path,
        preview=preview_dir,
        text_issues=content.issues,
        removals=content.removals,
        check=run_epubcheck(epub_path) if check else None,
        size=epub_path.stat().st_size,
        notes=[note] if note else [],
        contents=check_numbering(config),
        audit=[*package.issues, *book.issues],
        hints=book.hints,
    )
