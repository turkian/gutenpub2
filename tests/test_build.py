"""`gutenpub build` and the cover (specs: book-build, book-cover)."""

from __future__ import annotations

import io
import shutil
import socket
import warnings
import zipfile
from datetime import UTC, datetime

import pytest
from PIL import Image
from typer.testing import CliRunner

from conftest import MINI, find_line, make_config
from gutenpub import cover as cover_module
from gutenpub.build import build_book
from gutenpub.cli import app
from gutenpub.config import ConfigError, dump_config
from gutenpub.cover import fit_image, image_cover, text_cover, trim_borders
from gutenpub.epubcheck import CheckResult, find_command
from gutenpub.source import Source

needs_epubcheck = pytest.mark.skipif(find_command() is None, reason="EPUBCheck (java + jar) not available")


def make_book(tmp_path, cover=None, slug="gods-mini"):
    """books/<slug>/ with book.txt and a book.yaml for the Gods of Mars mini book."""
    book_dir = tmp_path / "books" / slug
    book_dir.mkdir(parents=True)
    (book_dir / "book.txt").write_bytes((MINI / "gods-mini.txt").read_bytes())
    source = Source.read(book_dir / "book.txt")
    data = {
        "structure": {
            "front": [{"line": find_line(source, "FOREWORD"), "kind": "foreword", "title": "Foreword"}],
            "chapters": [
                {
                    "line": source.lines.index("CHAPTER I") + 1,
                    "heading_lines": 2,
                    "label": "Chapter I",
                    "title": "The Plant Men",
                },
                {
                    "line": source.lines.index("CHAPTER II") + 1,
                    "heading_lines": 2,
                    "label": "Chapter II",
                    "title": "A Forest Battle",
                },
            ],
        },
        "drop": [
            {"lines": [23, find_line(source, "FOREWORD") - 1], "reason": "title page and table of contents"}
        ],
    }
    if cover:
        data["cover"] = cover
    config = make_config(source, **data)
    config.meta.title, config.meta.author = "The Gods of Mars", "Edgar Rice Burroughs"
    (book_dir / "book.yaml").write_text(dump_config(config), encoding="utf-8")
    return book_dir


def jpeg_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        return image.size


# --------------------------------------------------------------------------- 4.5 build command


@needs_epubcheck
def test_clean_build_with_epubcheck(tmp_path):
    """Also covers 5.2: EPUBCheck accepts the SVG cover page and the text-only cover."""
    make_book(tmp_path)
    result = CliRunner().invoke(
        app,
        [
            "build",
            "gods-mini",
            "--books-dir",
            str(tmp_path / "books"),
            "--build-dir",
            str(tmp_path / "build"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "visible-text check: 0 warning(s)" in result.output
    assert "epubcheck: 0 error(s), 0 fatal, 0 warning(s)" in result.output
    assert "MB)" in result.output and "removals:" in result.output
    assert (tmp_path / "build" / "gods-mini" / "gods-mini.epub").exists()
    assert not (tmp_path / "build" / "gods-mini" / "html").exists()  # the EPUB only, no browser preview


def test_epubcheck_error_fails_the_build(tmp_path, monkeypatch):
    make_book(tmp_path)
    failing = CheckResult(errors=1, fatals=0, warnings=0, messages=["ERROR RSC-005: injected"])
    monkeypatch.setattr("gutenpub.build.run_epubcheck", lambda path: failing)
    result = CliRunner().invoke(
        app,
        [
            "build",
            "gods-mini",
            "--books-dir",
            str(tmp_path / "books"),
            "--build-dir",
            str(tmp_path / "build"),
        ],
    )
    assert result.exit_code == 1
    assert "ERROR RSC-005: injected" in result.output


def test_report_shows_gutenberg_text_as_moved(tmp_path):
    report = build_book(make_book(tmp_path), tmp_path / "build", check=False)
    lines = report.lines()
    moved = lines.index("moved to pages of their own: 2 passage(s)")
    assert "Project Gutenberg header (" in lines[moved + 1]
    assert lines[moved + 1].endswith("-> Project Gutenberg page, after the cover")
    assert "Project Gutenberg licence and footer (" in lines[moved + 2]
    assert lines[moved + 2].endswith("-> Project Gutenberg License, at the end")
    removals = next(line for line in lines if line.startswith("removals:"))
    assert removals.startswith(f"removals: {len(report.removals) - 2} passage(s)")
    assert not any("Project Gutenberg header" in line for line in lines[lines.index(removals) :])


def test_build_without_network(tmp_path, monkeypatch):
    make_book(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("network access during build")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    report = build_book(tmp_path / "books" / "gods-mini", tmp_path / "build", check=False)
    assert report.epub.exists() and report.text_issues == []


def test_missing_book_yaml(tmp_path):
    result = CliRunner().invoke(app, ["build", "nope", "--books-dir", str(tmp_path)])
    assert result.exit_code == 2 and "run `gutenpub init` first" in result.output


def test_rebuild_epub_identical(tmp_path):
    book = make_book(tmp_path)
    when = datetime(2026, 12, 16, tzinfo=UTC)
    first = build_book(book, tmp_path / "a", check=False, modified=when)
    second = build_book(book, tmp_path / "b", check=False, modified=when)
    assert first.epub.read_bytes() == second.epub.read_bytes()
    assert sorted(p.name for p in (tmp_path / "a" / "gods-mini").iterdir()) == [
        "gods-mini.epub"
    ]  # no preview
    # Without a fixed date, only the package document (its build date) differs.
    second = build_book(book, tmp_path / "b", check=False)
    with zipfile.ZipFile(first.epub) as a, zipfile.ZipFile(second.epub) as b:
        for name in a.namelist():
            if name != "OEBPS/content.opf":  # carries the build date
                assert a.read(name) == b.read(name), name


# --------------------------------------------------------------------------- 5.1 composition


@pytest.fixture
def engraving(tmp_path):
    """A 2400x1800 picture with an 30 px white scanner border."""
    image = Image.new("RGB", (2400, 1800), "white")
    image.paste(Image.new("RGB", (2340, 1740), (90, 70, 50)), (30, 30))
    path = tmp_path / "engraving.png"
    image.save(path)
    return path


def test_composed_cover_size_and_format(engraving):
    data = image_cover(engraving, "Voyage au centre de la Terre", None, "Jules Verne")
    assert jpeg_size(data) == (1600, 2560)
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG" and not image.info.get("progressive") and "exif" not in image.info
        assert image.getpixel((800, 20)) != (255, 255, 255)  # border trimmed, picture at the top
        assert image.getpixel((800, 2400))[0] < 60  # dark title band


def test_trim_thin_border_only():
    framed = Image.new("RGB", (1000, 800), "white")
    framed.paste(Image.new("RGB", (960, 760), "black"), (20, 20))
    assert trim_borders(framed).size == (960, 760)
    off_centre = Image.new("RGB", (1000, 800), "white")
    off_centre.paste(Image.new("RGB", (300, 300), "black"), (600, 400))  # a white picture with a dark object
    assert trim_borders(off_centre).size == (1000, 800)


def test_small_image_not_enlarged():
    small = Image.new("RGB", (400, 300), "red")
    canvas = fit_image(small, 1600, 1638, (0, 0, 0))
    assert canvas.size == (1600, 1638)
    box = Image.eval(canvas, lambda v: 255 if v > 0 else 0).getbbox()
    assert (box[2] - box[0], box[3] - box[1]) == (400, 300)


def test_large_image_fills_area():
    canvas = fit_image(Image.new("RGB", (4000, 3000), "red"), 1600, 1638, (0, 0, 0))
    assert canvas.getpixel((0, 0)) == (255, 0, 0) and canvas.getpixel((1599, 1637)) == (255, 0, 0)


def test_font_fallback_warns(monkeypatch):
    monkeypatch.setattr(
        cover_module, "FONT_CANDIDATES", {"serif": ["/nope.ttf"], "serif-bold": ["/nope.ttf"]}
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert jpeg_size(text_cover("Title", None, "Author")) == (1600, 2560)
    assert any("default font" in str(w.message) for w in caught)


# --------------------------------------------------------------------------- 5.2 / 5.3 text cover and credit


def test_text_only_cover_noted(tmp_path):
    report = build_book(make_book(tmp_path), tmp_path / "build", check=False)
    assert "the cover is text-only (no image chosen)" in report.notes
    with zipfile.ZipFile(report.epub) as archive:
        assert jpeg_size(archive.read("OEBPS/images/cover.jpg")) == (1600, 2560)
        cover_page = archive.read("OEBPS/text/cover.xhtml").decode()
    assert 'viewBox="0 0 1600 2560"' in cover_page and 'preserveAspectRatio="xMidYMid meet"' in cover_page
    assert "cover.css" in cover_page


def test_image_cover_used(tmp_path, engraving):
    cover = {
        "mode": "image",
        "file": "cache/cover/candidate-1.png",
        "artist": "Édouard Riou",
        "licence": "Public domain",
        "source_url": "https://commons.wikimedia.org/wiki/File:Riou.png",
    }
    book = make_book(tmp_path, cover=cover)
    (book / "cache" / "cover").mkdir(parents=True)
    (book / "cache" / "cover" / "candidate-1.png").write_bytes(engraving.read_bytes())
    report = build_book(book, tmp_path / "build", check=False)
    assert report.notes == []
    with zipfile.ZipFile(report.epub) as archive:
        assert "Édouard Riou" in archive.read("OEBPS/text/rights.xhtml").decode()


def test_missing_credit_stops_build(tmp_path):
    book = make_book(
        tmp_path,
        cover={
            "mode": "image",
            "file": "cache/cover/x.jpg",
            "artist": "Riou",
            "source_url": "https://example.org",
        },
    )
    with pytest.raises(ConfigError) as exc:
        build_book(book, tmp_path / "build", check=False)
    assert [i.path for i in exc.value.issues] == ["cover.licence"]
    result = CliRunner().invoke(
        app,
        [
            "build",
            "gods-mini",
            "--books-dir",
            str(tmp_path / "books"),
            "--build-dir",
            str(tmp_path / "build"),
        ],
    )
    assert result.exit_code == 2 and "cover.licence" in result.output


# --------------------------------------------------------------------------- 10.4 one command


def test_make_from_text_file_and_hand_edits_kept(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from gutenpub.cli import app

    monkeypatch.chdir(tmp_path)  # no .env with a real key
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))
    source = tmp_path / "gods.txt"
    shutil.copyfile(MINI / "gods-mini.txt", source)
    args = ["make", str(source), "--books-dir", "books", "--build-dir", "build", "--no-check"]

    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    book_dir = tmp_path / "books" / "the-gods-of-mars"
    epub = tmp_path / "build" / "the-gods-of-mars" / "the-gods-of-mars.epub"
    assert (book_dir / "book.yaml").is_file() and epub.is_file()
    assert "Wrote books/the-gods-of-mars/book.yaml" in result.output
    assert "Built build/the-gods-of-mars/the-gods-of-mars.epub, but NOT REVIEWED" in result.output
    assert "text-only" in result.output  # no network in tests: the cover search found nothing

    edited = "# edited by hand\n" + (book_dir / "book.yaml").read_text()
    (book_dir / "book.yaml").write_text(edited)
    again = CliRunner().invoke(app, args)
    assert again.exit_code == 0, again.output
    assert "Using the existing" in again.output and "Wrote" not in again.output
    assert (book_dir / "book.yaml").read_text() == edited
