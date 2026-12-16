"""Shared helpers: fixture paths and small synthetic books."""

from __future__ import annotations

from pathlib import Path

import pytest

from gutenpub.config import BookConfig, parse_config
from gutenpub.source import Source

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Cover search never reaches the network in tests: every request answers 404 at once."""
    import httpx

    from gutenpub import coversources

    monkeypatch.setattr(
        coversources, "DEFAULT_TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(404))
    )
    monkeypatch.setattr(coversources, "DEFAULT_DELAY", 0.0)
    monkeypatch.setenv("GUTENPUB_CONTACT", "https://example.org/gutenpub-tests")


MINI = FIXTURES / "mini"
BOOKS = FIXTURES / "books"  # simulated Gutenberg books, a few pages each (see books/README.md)
NOVEL = BOOKS / "the-lanterns-of-vell.txt"  # contents list, CHAPTER I + title line, foreword; BOM, CRLF
FRENCH = BOOKS / "le-phare-des-brumes.txt"  # lone roman numerals, guillemets, shouted one-line replies
STORY = BOOKS / "the-quiet-orchard.txt"  # no chapters, repeated title and byline, indented quotations
MAGAZINE = BOOKS / "uncharted-worlds-1931-06.txt"  # four stories by byline, a serial, readers' letters
IDOL = BOOKS / "the-idol-in-the-clay.txt"  # `_N. Title._` headings, as in The Call of Cthulhu (PG 68283)
LAMPS = BOOKS / "the-three-lamps.txt"  # `1. Title` and `__Chapter 3__` headings in one book


def find_line(source: Source, prefix: str, start: int = 1) -> int:
    """First line (>= start) whose stripped text starts with `prefix`."""
    for number in range(start, source.line_count + 1):
        if source.line(number).strip().startswith(prefix):
            return number
    raise LookupError(prefix)


def body_bounds(source: Source) -> dict[str, int]:
    return {"start": find_line(source, "*** START OF") + 1, "end": find_line(source, "*** END OF") - 1}


def make_config(source: Source, language: str = "en", **sections) -> BookConfig:
    data = {
        "source": {"sha256": source.sha256},
        "meta": {"title": "Test", "author": "Author", "language": language},
        "body": body_bounds(source),
    }
    data.update(sections)
    return parse_config(data)


def synthetic(body: str) -> Source:
    """A tiny Gutenberg-like book: header, START marker, `body`, END marker, licence."""
    text = (
        "The Project Gutenberg eBook of Test\n\nTitle: Test\n\n"
        "*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n"
        f"{body}\n"
        "*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\n\nProject Gutenberg License text.\n"
    )
    return Source.from_text(text)


@pytest.fixture(scope="session")
def verne() -> Source:
    return Source.read(MINI / "verne-mini.txt")


@pytest.fixture(scope="session")
def gods() -> Source:
    return Source.read(MINI / "gods-mini.txt")
