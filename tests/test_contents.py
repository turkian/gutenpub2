"""The contents must read in order: the numbering gate, the build refusal and the review input."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from conftest import FRENCH, MAGAZINE, NOVEL, STORY
from gutenpub.analyse import analyse, draft_config
from gutenpub.build import build_book
from gutenpub.cleanup import clean_book
from gutenpub.cli import app
from gutenpub.config import dump_config, parse_config
from gutenpub.excerpts import review_excerpts
from gutenpub.gates import check_numbering, run_gates
from gutenpub.source import Source


@pytest.fixture(scope="module")
def magazine():
    source = Source.read(MAGAZINE)
    analysis = analyse(source)
    return source, analysis, draft_config(analysis)


def flattened(config):
    """The old mistake: every story's chapters in one top-level list."""
    data = config.to_yaml_data()
    works = data["structure"].pop("works")
    data["structure"]["chapters"] = [c for w in works for c in w.get("chapters", [])]
    return parse_config(data)


def test_anthology_draft_reads_in_order(magazine):
    _source, _analysis, config = magazine
    assert len(config.structure.works) == 4
    assert check_numbering(config) == []


def test_flattened_anthology_is_an_error(magazine):
    source, analysis, config = magazine
    issues = check_numbering(flattened(config))
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == "error" and issue.code == "toc_numbering"
    assert (
        "goes back from “Chapter XII” to “Chapter I”" in issue.message and "structure.works" in issue.message
    )
    report = run_gates(flattened(config), source, analysis=analysis, epubcheck=False)
    assert "toc_numbering" in {e.code for e in report.errors}  # blocks the review: the loop must patch


@pytest.mark.parametrize("path", [NOVEL, FRENCH, STORY], ids=lambda p: p.stem)
def test_ordinary_books_pass(path):
    config = draft_config(analyse(Source.read(path)))
    assert check_numbering(config) == []


def test_repeated_label_is_an_error():
    config = parse_config(
        {
            "source": {"sha256": "0" * 64},
            "meta": {"title": "T", "author": "A", "language": "en"},
            "body": {"start": 1, "end": 100},
            "structure": {
                "chapters": [
                    {"line": 10, "label": "Chapter I"},
                    {"line": 20, "label": "Chapter II"},
                    {"line": 30, "label": "Chapter II"},
                ]
            },
        }
    )
    issues = check_numbering(config)
    assert len(issues) == 1 and "appears twice (lines 20 and 30)" in issues[0].message


def test_review_sees_the_contents(magazine):
    source, analysis, config = magazine
    text = review_excerpts(config, clean_book(config, source), source, analysis)
    outline = text.split("contents as the reader will see it", 1)[1]
    assert (
        outline.index("The Drowned Moon")
        < outline.index("Chapter VIII")
        < outline.index("The Glass Men of Orrin")
    )
    assert "        Chapter I  [chapter, line" in outline  # chapters indented under their story


def test_build_refuses_scrambled_contents(tmp_path, magazine):
    _source, _analysis, config = magazine
    book_dir = tmp_path / "books" / "uncharted-worlds"
    book_dir.mkdir(parents=True)
    (book_dir / "book.txt").write_bytes((MAGAZINE).read_bytes())
    (book_dir / "book.yaml").write_text(dump_config(flattened(config)), encoding="utf-8")

    report = build_book(book_dir, tmp_path / "build", check=False)
    assert report.epub.exists() and not report.ok and report.valid
    assert "contents check: 1 error(s)" in report.lines()

    result = CliRunner().invoke(
        app,
        [
            "build",
            "uncharted-worlds",
            "--books-dir",
            str(tmp_path / "books"),
            "--build-dir",
            str(tmp_path / "build"),
            "--no-check",
        ],
    )
    assert result.exit_code == 3
    assert "NOT READY" in result.output and "out of order" in result.output
