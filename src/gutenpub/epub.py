"""Package rendered pages into an EPUB 3, and write the browser preview.

The package is written by hand (OPF, nav, zip) to keep full control over determinism:
fixed zip timestamps, `mimetype` stored first, every page declared as
application/xhtml+xml (guide: OPF-043), and a reader menu built from the book tree in
reading order (guide: NAV-011). Only `dcterms:modified` carries the build date.
"""

from __future__ import annotations

import uuid
import zipfile
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from gutenpub.config import Meta
from gutenpub.html import NavEntry, Page, Rendered, attr, inline, strings_for, xhtml_document

ZIP_DATE = (1980, 1, 1, 0, 0, 0)
CONTAINER_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
    '  <rootfiles>\n'
    '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
    "  </rootfiles>\n"
    "</container>\n"
)


def asset(name: str) -> str:
    return resources.files("gutenpub.assets").joinpath(name).read_text(encoding="utf-8")


def book_identifier(meta: Meta) -> str:
    """Stable identifier: derived from the Gutenberg ebook number, or title and author."""
    seed = (
        f"https://www.gutenberg.org/ebooks/{meta.gutenberg_id}"
        if meta.gutenberg_id
        else f"gutenpub:{meta.title}|{meta.author}"
    )
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, seed)}"


def page_href(page_id: str) -> str:
    return f"text/{page_id}.xhtml"


# --------------------------------------------------------------------------- nav and opf


def _nav_list(entries: list[NavEntry], href) -> str:
    items = []
    for entry in entries:
        sub = _nav_list(entry.children, href) if entry.children else ""
        items.append(f'<li><a href="{attr(href(entry.page))}">{inline(entry.label)}</a>{sub}</li>')
    return "<ol>" + "".join(items) + "</ol>"


def nav_document(rendered: Rendered, language: str) -> str:
    s = strings_for(language)
    landmarks = [
        f'<li><a epub:type="{p.landmark}" href="{page_href(p.id)}">{inline(p.title)}</a></li>'
        for p in rendered.pages
        if p.landmark
    ]
    lang = attr(language)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}">\n'
        f'<head>\n<meta charset="utf-8"/>\n<title>{inline(s["contents"])}</title>\n'
        '<link rel="stylesheet" type="text/css" href="css/book.css"/>\n</head>\n<body>\n'
        f'<nav epub:type="toc" id="toc"><h1>{inline(s["contents"])}</h1>{_nav_list(rendered.toc, page_href)}</nav>\n'
        f'<nav epub:type="landmarks" id="landmarks" hidden="hidden"><h2>{inline(s["landmarks"])}</h2>'
        f'<ol>{"".join(landmarks)}</ol></nav>\n'
        "</body>\n</html>\n"
    )


A11Y_SUMMARY = {
    "en": "Reflowable text with a structured table of contents, headings in reading order and a described "
          "cover image. No hazards. The text is the public-domain Project Gutenberg edition.",
    "fr": "Texte recomposable avec une table des matières structurée, des titres dans l’ordre de lecture et "
          "une image de couverture décrite. Aucun risque. Le texte est l’édition du domaine public du Project Gutenberg.",
}


def accessibility_metadata(language: str) -> str:
    """schema.org accessibility properties (EPUB Accessibility 1.1 discovery metadata)."""
    summary = A11Y_SUMMARY["fr" if language.lower().startswith("fr") else "en"]
    entries = [
        ("accessMode", "textual"), ("accessMode", "visual"), ("accessModeSufficient", "textual"),
        ("accessibilityFeature", "structuralNavigation"), ("accessibilityFeature", "tableOfContents"),
        ("accessibilityFeature", "readingOrder"), ("accessibilityFeature", "alternativeText"),
        ("accessibilityHazard", "none"), ("accessibilitySummary", summary),
    ]
    return "".join(f'    <meta property="schema:{name}">{inline(value)}</meta>\n' for name, value in entries)


COLLECTIVE_AUTHORS = {"various", "anonymous", "unknown", "divers", "anonyme", "inconnu", "collectif"}


def file_as(name: str) -> str | None:
    """Sort form of a personal name, library style ("Honoré de Balzac" -> "Balzac, Honoré de");
    None for collective names, single names and names already in sort form."""
    words = name.split()
    if len(words) < 2 or name.strip().lower() in COLLECTIVE_AUTHORS or "," in name or " and " in name:
        return None
    return f"{words[-1]}, {' '.join(words[:-1])}"


def person_metadata(element: str, ident: str, name: str, role: str) -> str:
    """dc:creator / dc:contributor refined with a MARC relator role and a sort name."""
    lines = [f'    <dc:{element} id="{ident}">{inline(name)}</dc:{element}>\n',
             f'    <meta refines="#{ident}" property="role" scheme="marc:relators">{role}</meta>\n']
    sort = file_as(name)
    if sort:
        lines.append(f'    <meta refines="#{ident}" property="file-as">{inline(sort)}</meta>\n')
    return "".join(lines)


def package_document(meta: Meta, rendered: Rendered, modified: datetime) -> str:
    lang = attr(meta.language)
    items = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css-book" href="css/book.css" media-type="text/css"/>',
        '<item id="css-cover" href="css/cover.css" media-type="text/css"/>',
        '<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>',
    ]
    spine = []
    for page in rendered.pages:
        props = f' properties="{" ".join(page.properties)}"' if page.properties else ""
        items.append(f'<item id="p-{page.id}" href="{page_href(page.id)}" media-type="application/xhtml+xml"{props}/>')
        spine.append(f'<itemref idref="p-{page.id}"/>')
    source = (
        f"\n    <dc:source>https://www.gutenberg.org/ebooks/{meta.gutenberg_id}</dc:source>" if meta.gutenberg_id else ""
    )
    subtitle = f"\n    <dc:description>{inline(meta.subtitle)}</dc:description>" if meta.subtitle else ""
    stamp = modified.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="bookid">{book_identifier(meta)}</dc:identifier>\n'
        f'    <dc:title id="title">{inline(meta.title)}</dc:title>\n'
        '    <meta refines="#title" property="title-type">main</meta>\n'
        + person_metadata("creator", "creator", meta.author, "aut")
        + (person_metadata("contributor", "illustrator", meta.illustrator, "ill") if meta.illustrator else "")
        + f"    <dc:language>{lang}</dc:language>{source}{subtitle}\n"
        "    <dc:rights>Public domain in the United States (text from Project Gutenberg).</dc:rights>\n"
        f'    <meta property="dcterms:modified">{stamp}</meta>\n'
        + accessibility_metadata(meta.language) +
        '    <meta name="cover" content="cover-image"/>\n'
        "  </metadata>\n"
        "  <manifest>\n    " + "\n    ".join(items) + "\n  </manifest>\n"
        "  <spine>\n    " + "\n    ".join(spine) + "\n  </spine>\n"
        "</package>\n"
    )


# --------------------------------------------------------------------------- writers


def epub_files(meta: Meta, rendered: Rendered, cover_jpeg: bytes, modified: datetime) -> list[tuple[str, bytes]]:
    """(path, bytes) of every file in the package, in archive order."""
    files: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        ("META-INF/container.xml", CONTAINER_XML.encode()),
        ("OEBPS/content.opf", package_document(meta, rendered, modified).encode()),
        ("OEBPS/nav.xhtml", nav_document(rendered, meta.language).encode()),
        ("OEBPS/css/book.css", asset("book.css").encode()),
        ("OEBPS/css/cover.css", asset("cover.css").encode()),
        ("OEBPS/images/cover.jpg", cover_jpeg),
    ]
    for page in rendered.pages:
        files.append((f"OEBPS/{page_href(page.id)}", xhtml_document(page, meta.language, "../css/").encode()))
    return files


def write_epub(path: Path, files: list[tuple[str, bytes]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            archive.writestr(info, data)


def write_preview(directory: Path, meta: Meta, rendered: Rendered, cover_jpeg: bytes) -> list[Path]:
    """Browser preview: one .html per page, an index, prev/next links. Returns written files."""
    s = strings_for(meta.language)
    (directory / "css").mkdir(parents=True, exist_ok=True)
    (directory / "images").mkdir(parents=True, exist_ok=True)
    written = []
    for name in ("book.css", "cover.css", "preview.css"):
        target = directory / "css" / name
        target.write_text(asset(name), encoding="utf-8")
        written.append(target)
    (directory / "images" / "cover.jpg").write_bytes(cover_jpeg)
    written.append(directory / "images" / "cover.jpg")

    pages = rendered.pages
    preview_css = '<link rel="stylesheet" type="text/css" href="css/preview.css"/>\n'
    for i, page in enumerate(pages):
        prev_link = f'<a rel="prev" href="{pages[i - 1].id}.html">← {inline(s["previous"])}</a>' if i else "<span></span>"
        next_link = (
            f'<a rel="next" href="{pages[i + 1].id}.html">{inline(s["next"])} →</a>' if i + 1 < len(pages) else "<span></span>"
        )
        browse = f'<nav class="browse">{prev_link}<a href="index.html">{inline(s["contents"])}</a>{next_link}</nav>\n'
        target = directory / f"{page.id}.html"
        target.write_text(xhtml_document(page, meta.language, "css/", preview_css, browse), encoding="utf-8")
        written.append(target)

    items = "".join(f'<li><a href="{p.id}.html">{inline(p.title)}</a></li>' for p in pages)
    index = Page(
        id="index",
        title=meta.title,
        body=(
            f'<p><a href="{pages[0].id}.html"><img src="images/cover.jpg" alt="{attr(s["cover"])}" '
            f'style="max-width:12em"/></a></p>\n<h1>{inline(meta.title)}</h1>\n'
            f'<nav class="contents"><ol>{items}</ol></nav>'
        ),
    )
    target = directory / "index.html"
    target.write_text(xhtml_document(index, meta.language, "css/", preview_css), encoding="utf-8")
    written.append(target)
    return written


def build_time() -> datetime:
    """Build date: now, or SOURCE_DATE_EPOCH for reproducible builds."""
    import os

    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    return datetime.fromtimestamp(int(epoch), UTC) if epoch else datetime.now(UTC).replace(microsecond=0)
