"""HTML pages, preview and EPUB package (spec: book-build)."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import BOOKS, find_line, make_config, synthetic
from PIL import Image

from gutenpub.cleanup import clean_book
from gutenpub.config import parse_config
from gutenpub.epub import asset, book_identifier, epub_files, write_epub, write_preview
from gutenpub.html import render_book
from gutenpub.source import Source

MODIFIED = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def cover_jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 26), "navy").save(buffer, "JPEG")
    return buffer.getvalue()


def render(config, source, ext="xhtml"):
    content = clean_book(config, source)
    cover = "../images/cover.jpg" if ext == "xhtml" else "images/cover.jpg"
    return render_book(config, content, lambda page: f"{page}.{ext}", cover)


def gods_config(gods, **extra):
    chapters = [
        {"line": gods.lines.index("CHAPTER I") + 1, "heading_lines": 2, "label": "Chapter I", "title": "The Plant Men"},
        {"line": gods.lines.index("CHAPTER II") + 1, "heading_lines": 2, "label": "Chapter II"},
    ]
    data = {
        "structure": {"front": [{"line": find_line(gods, "FOREWORD"), "kind": "foreword", "title": "Foreword"}],
                      "chapters": chapters},
        "drop": [{"lines": [23, find_line(gods, "FOREWORD") - 1], "reason": "title page and table of contents"}],
    }
    data.update(extra)
    config = make_config(gods, **data)
    config.meta.title, config.meta.author, config.meta.gutenberg_id = "The Gods of Mars", "Edgar Rice Burroughs", 64
    return config


def parts_book():
    """Two parts of ten chapters each."""
    lines = []
    for p in (1, 2):
        lines += ["", f"PART {p}", ""]
        for c in range(1, 11):
            lines += [f"CHAPTER {p}.{c}", "", f"Text of chapter {p}.{c}.", ""]
    source = synthetic("\n".join(lines))
    parts = []
    for p in (1, 2):
        part_line = find_line(source, f"PART {p}")
        chapters = [{"line": find_line(source, f"CHAPTER {p}.{c}", part_line)} for c in range(1, 11)]
        parts.append({"line": part_line, "title": f"Part {p}", "chapters": chapters})
    return source, make_config(source, structure={"parts": parts})


def opf_of(files) -> str:
    return dict(files)["OEBPS/content.opf"].decode()


def spine_ids(opf: str) -> list[str]:
    return re.findall(r'<itemref idref="p-([^"]+)"/>', opf)


# --------------------------------------------------------------------------- 4.1 preview


def test_preview_pages_reachable_in_reading_order(tmp_path, gods, cover_jpeg):
    config = gods_config(gods)
    rendered = render(config, gods, "html")
    write_preview(tmp_path, config.meta, rendered, cover_jpeg)
    index = (tmp_path / "index.html").read_text()
    assert 'href="cover.html"' in index

    visited, page = [], "cover"
    while page:
        visited.append(page)
        html = (tmp_path / f"{page}.html").read_text()
        match = re.search(r'<a rel="next" href="([^"]+)\.html"', html)
        page = match.group(1) if match else None
    assert visited == [p.id for p in rendered.pages]
    assert visited[:5] == ["cover", "gutenberg", "title", "rights", "contents"]
    assert visited[-2:] == ["licence", "colophon"]
    assert (tmp_path / "css" / "preview.css").exists() and (tmp_path / "images" / "cover.jpg").exists()


def test_preview_navigation_not_in_epub(gods, cover_jpeg):
    files = epub_files(gods_config(gods).meta, render(gods_config(gods), gods), cover_jpeg, MODIFIED)
    for name, data in files:
        assert b'class="browse"' not in data, name
        assert b"preview.css" not in data, name


# --------------------------------------------------------------------------- 4.2 front and back matter


def test_cover_credit_on_rights_and_colophon(gods):
    cover = {"mode": "image", "file": "cache/cover/1.jpg", "artist": "Édouard Riou", "licence": "public domain",
             "source_url": "https://commons.wikimedia.org/wiki/File:Riou.jpg"}
    rendered = render(gods_config(gods, cover=cover), gods)
    pages = {p.id: p for p in rendered.pages}
    for page_id in ("rights", "colophon"):
        assert "Édouard Riou, public domain" in pages[page_id].body
        assert "https://commons.wikimedia.org/wiki/File:Riou.jpg" in pages[page_id].body


def test_rights_page_mentions_public_domain_and_ebook(gods):
    rights = next(p for p in render(gods_config(gods), gods).pages if p.id == "rights")
    assert "public domain" in rights.body and "eBook #64" in rights.body
    assert "typographic" in rights.body  # text-only cover credit


def test_colophon_counts_removals_and_typography(gods):
    config = gods_config(gods)
    content = clean_book(config, gods)
    colophon = render_book(config, content, str, "c.jpg").pages[-1]
    removed = [r for r in content.removals if not r.moved_to]
    assert len(removed) == len(content.removals) - 2  # the header and the licence are moved, not removed
    assert f"({len(removed)} passages" in colophon.body
    assert "Kept on pages of their own: the Project Gutenberg credits" in colophon.body
    assert "title page and table of contents" in colophon.body
    assert "Typography profile “en”" in colophon.body


# --------------------------------------------------------------------------- D16 Project Gutenberg pages


def test_volunteers_credited_after_the_cover(verne):
    config = make_config(verne, "fr", structure={"chapters": [{"line": 58, "label": "I"}]})
    config.meta.gutenberg_id = 4791
    pages = render(config, verne).pages
    assert [p.id for p in pages[:3]] == ["cover", "gutenberg", "title"]
    body = pages[1].body
    assert "Carlo Traverso, Robert Rowe, Charles Franks and the Online Distributed Proofreading Team." in body
    assert "Revised by Richard Tonsing." in body
    assert '<a href="https://www.gutenberg.org/ebooks/4791">#4791</a>' in body
    assert "<dt>Date de publication</dt><dd>December 1, 2003</dd>" in body
    assert "<dt>Dernière mise à jour</dt><dd>May 12, 2023</dd>" in body
    # The 1.E.1 sentence, word for word and marked as English in a French book.
    assert '<blockquote class="pg-notice" lang="en" xml:lang="en"><p>This ebook is for the use of anyone' in body
    assert "you will have to check the laws of the country where you are located before using this eBook." in body


def test_full_licence_included():
    source = Source.read(BOOKS / "all-cats-are-gray.txt")
    config = make_config(source)
    pages = {p.id: p for p in render(config, source).pages}
    licence = pages["licence"]
    assert licence.matter == "backmatter" and list(pages)[-2:] == ["licence", "colophon"]
    for text in ("THE FULL PROJECT GUTENBERG LICENSE", "Section 1. General Terms of Use", "1.E.1. The following",
                 "Section 5. General Information About Project Gutenberg"):
        assert text in licence.body, text
    assert "*** END OF" not in licence.body
    assert "<h2>Section 1. General Terms of Use and Redistributing" in licence.body
    assert '<div class="licence-text" lang="en" xml:lang="en">' in licence.body
    assert '<a href="licence.xhtml">Project Gutenberg License</a>' in pages["gutenberg"].body
    assert "Greg Weeks, David Wilson and the Online Distributed Proofreading Team" in pages["gutenberg"].body
    assert '<a href="licence.xhtml">' in pages["contents"].body


def test_rights_page_no_longer_says_removed(gods):
    rights = next(p for p in render(gods_config(gods), gods).pages if p.id == "rights")
    assert "removed" not in rights.body and "Project Gutenberg" in rights.body


def test_no_gutenberg_pages_for_another_source():
    source = Source.from_text("A STORY\n\nOnce upon a time.\n\nThe end.\n")
    config = parse_config({"source": {"sha256": source.sha256}, "body": {"start": 1, "end": 5},
                           "meta": {"title": "A Story", "author": "Me", "language": "en"}})
    ids = [p.id for p in render(config, source).pages]
    assert "gutenberg" not in ids and "licence" not in ids


def test_french_strings(verne):
    config = make_config(verne, "fr", structure={"chapters": [{"line": 58, "label": "I"}]})
    titles = [p.title for p in render(config, verne).pages]
    assert "Table des matières" in titles and "À propos de cette édition" in titles


def test_title_page(gods):
    title = next(p for p in render(gods_config(gods), gods).pages if p.id == "title")
    assert "The Gods of Mars" in title.body and "Edgar Rice Burroughs" in title.body


# --------------------------------------------------------------------------- 4.3 package


def test_novel_without_parts_spine(gods, cover_jpeg):
    files = epub_files(gods_config(gods).meta, render(gods_config(gods), gods), cover_jpeg, MODIFIED)
    ids = spine_ids(opf_of(files))
    assert ids == ["cover", "gutenberg", "title", "rights", "contents", "front-001", "chapter-001", "chapter-002",
                   "licence", "colophon"]
    assert not any(i.startswith("part") for i in ids)


def test_parts_in_menu(cover_jpeg):
    source, config = parts_book()
    rendered = render(config, source)
    files = epub_files(config.meta, rendered, cover_jpeg, MODIFIED)
    ids = spine_ids(opf_of(files))
    assert ids[5] == "part-001" and ids[16] == "part-002"
    parts = [e for e in rendered.toc if e.page.startswith("part")]
    assert [p.label for p in parts] == ["Part 1", "Part 2"]
    assert [len(p.children) for p in parts] == [10, 10]
    nav = dict(files)["OEBPS/nav.xhtml"].decode()
    assert nav.count("<ol>") == 1 + 2 + 1  # toc, two nested part lists, landmarks


def test_nav_follows_spine_order(cover_jpeg):
    source, config = parts_book()
    files = epub_files(config.meta, render(config, source), cover_jpeg, MODIFIED)
    nav = dict(files)["OEBPS/nav.xhtml"].decode().split('epub:type="landmarks"')[0]
    nav_pages = re.findall(r'href="text/([^"]+)\.xhtml"', nav)
    spine = spine_ids(opf_of(files))
    assert nav_pages == [p for p in spine if p in nav_pages]


def test_every_page_is_xhtml_and_metadata(gods, cover_jpeg):
    config = gods_config(gods)
    opf = opf_of(epub_files(config.meta, render(config, gods), cover_jpeg, MODIFIED))
    for href, media in re.findall(r'href="(text/[^"]+)" media-type="([^"]+)"', opf):
        assert media == "application/xhtml+xml", href
    for expected in ('<dc:title id="title">The Gods of Mars</dc:title>',
                     '<dc:creator id="creator">Edgar Rice Burroughs</dc:creator>',
                     '<meta refines="#creator" property="role" scheme="marc:relators">aut</meta>',
                     '<meta refines="#creator" property="file-as">Burroughs, Edgar Rice</meta>',
                     "<dc:language>en</dc:language>", "https://www.gutenberg.org/ebooks/64",
                     "<dc:rights>", 'properties="cover-image"', '<meta name="cover" content="cover-image"/>',
                     '<meta property="dcterms:modified">2026-12-15T12:00:00Z</meta>'):
        assert expected in opf


def test_stable_identifier(gods):
    config = gods_config(gods)
    assert book_identifier(config.meta) == book_identifier(gods_config(gods).meta)
    assert book_identifier(config.meta).startswith("urn:uuid:")


def test_reader_friendly_stylesheet():
    css = asset("book.css")
    body_rule = re.search(r"(?m)^body\s*\{([^}]*)\}", css).group(1)
    assert "font-family" not in body_rule
    assert "px" not in css.replace("1px solid", "")  # relative units, except hairline rules
    assert "page-break-after: avoid" in css


def test_mimetype_first_and_stored(tmp_path, gods, cover_jpeg):
    path = tmp_path / "book.epub"
    write_epub(path, epub_files(gods_config(gods).meta, render(gods_config(gods), gods), cover_jpeg, MODIFIED))
    with zipfile.ZipFile(path) as archive:
        first = archive.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert archive.read("mimetype") == b"application/epub+zip"


# --------------------------------------------------------------------------- 4.4 determinism


def test_rebuild_is_byte_identical(tmp_path, gods, cover_jpeg):
    outputs = []
    for run in ("a", "b"):
        config = gods_config(gods)
        write_preview(tmp_path / run, config.meta, render(config, gods, "html"), cover_jpeg)
        write_epub(tmp_path / run / "book.epub", epub_files(config.meta, render(config, gods), cover_jpeg, MODIFIED))
        outputs.append({p.relative_to(tmp_path / run): p.read_bytes() for p in (tmp_path / run).rglob("*") if p.is_file()})
    assert outputs[0] == outputs[1]
    assert Path("book.epub") in outputs[0]


# --------------------------------------------------------------------------- 10.2 / 10.3 reading design, accessibility


def page_body(rendered, page_id: str) -> str:
    return next(p for p in rendered.pages if p.id == page_id).body


def test_chapter_opening(gods):
    rendered = render(gods_config(gods), gods)
    body = page_body(rendered, "chapter-001")
    assert body.startswith('<h1><span class="label">Chapter I</span> <span class="title">The Plant Men</span></h1>')
    first, second = re.findall(r"<p[^>]*>.*?</p>", body)[:2]
    assert first.startswith('<p class="first"><span class="lead">As I stood upon</span> the bluff')
    assert second.startswith("<p>")  # later paragraphs are indented
    assert next(p for p in rendered.pages if p.id == "chapter-001").body_class == "opening"
    label_only = page_body(rendered, "chapter-002")
    assert label_only.startswith('<h1 class="single">Chapter II</h1>')


def test_no_indent_after_break_and_lead_respects_emphasis():
    from gutenpub.blocks import EM_CLOSE, EM_OPEN, Break, Paragraph
    from gutenpub.html import lead_in, render_blocks

    html_text = render_blocks([Paragraph("One two three four five.", [1]), Paragraph("Next.", [3]), Break(5),
                               Paragraph("After the break.", [7])], lead=True)
    assert html_text.splitlines() == [
        '<p class="first"><span class="lead">One two three</span> four five.</p>',
        "<p>Next.</p>",
        '<hr class="break"/>',
        '<p class="first">After the break.</p>',
    ]
    assert lead_in(f"It was {EM_OPEN}Saknussemm{EM_CLOSE} who wrote") == ("It was", f" {EM_OPEN}Saknussemm{EM_CLOSE} who wrote")
    assert lead_in(f"{EM_OPEN}Rubens{EM_CLOSE} said") == ("", f"{EM_OPEN}Rubens{EM_CLOSE} said")
    assert lead_in("— Mais oui, dit-il.") == ("— Mais oui,", " dit-il.")


def test_book_typography_stylesheet():
    css = asset("book.css")
    body = re.search(r"(?m)^body \{([^}]*)\}", css).group(1)
    assert "line-height: 1.5;" in body and "text-align: justify" in body and "hyphens: auto" in body
    paragraph = re.search(r"(?m)^p \{([^}]*)\}", css).group(1)
    assert "text-indent: 1.4em" in paragraph and "margin: 0 0 0.6em" in paragraph  # indent plus a gap
    assert not re.search(r"line-height|text-align|font-size|hyphens", paragraph)  # the reader's settings win
    assert re.search(r"p\.first \{ text-indent: 0; \}", css)
    assert ".lead { font-variant: small-caps" in css
    assert "color" not in css.replace("currentColor", "")  # night modes keep working


def test_accessibility_metadata(gods, cover_jpeg):
    config = gods_config(gods)
    files = dict(epub_files(config.meta, render(config, gods), cover_jpeg, MODIFIED))
    opf = files["OEBPS/content.opf"].decode()
    for prop in ("accessMode", "accessModeSufficient", "accessibilityFeature", "accessibilityHazard",
                 "accessibilitySummary"):
        assert f'<meta property="schema:{prop}">' in opf
    cover = files["OEBPS/text/cover.xhtml"].decode()
    assert 'role="img" aria-label="Cover of The Gods of Mars by Edgar Rice Burroughs"' in cover
    assert "<title>Cover of The Gods of Mars by Edgar Rice Burroughs</title>" in cover
