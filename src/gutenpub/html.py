"""Render the cleaned book into XHTML pages, shared by the browser preview and the EPUB.

Pages are produced in reading order (the EPUB spine): cover, Project Gutenberg credits,
title page, rights page, contents, front matter, body (work/part divider pages only for
explicit levels, then chapters), back matter, Project Gutenberg licence, colophon. Internal links are made by a `link` function so the
same pages work as preview `.html` files and as EPUB `.xhtml` files.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass, field

from gutenpub.blocks import (
    EM_CLOSE,
    EM_OPEN,
    Block,
    BookContent,
    Break,
    Caption,
    LineBlock,
    Paragraph,
    Section,
)
from gutenpub.config import BookConfig
from gutenpub.gutenberg import LICENCE_URL, SHOWN_FIELDS, GutenbergMatter
from gutenpub.typography import PROFILES

COVER_SIZE = (1600, 2560)

STRINGS = {
    "en": {
        "cover": "Cover",
        "title_page": "Title page",
        "rights": "Rights",
        "contents": "Contents",
        "colophon": "About this edition",
        "by": "by",
        "previous": "Previous",
        "next": "Next",
        "landmarks": "Landmarks",
        "start": "Start of the book",
        "gutenberg": "Project Gutenberg eBook #{id}",
        "rights_text": (
            "The text of this book is in the public domain in the United States. It comes from "
            "Project Gutenberg{ebook}.",
            "This is not an official Project Gutenberg edition: the layout was rebuilt for e-readers. "
            "Made for personal reading.",
        ),
        "pg_page": "Project Gutenberg",
        "pg_lead": "This book comes from Project Gutenberg, the oldest digital library, made by volunteers.",
        "pg_fields": {
            "title": "Title", "author": "Author", "translator": "Translator", "editor": "Editor",
            "illustrator": "Illustrator", "original publication": "Original publication",
            "release date": "Release date", "updated": "Most recently updated", "ebook": "eBook",
            "credits": "Produced by",
        },
        "pg_licence_link": "The full Project Gutenberg License is at the end of this book.",
        "pg_licence_online": "The full Project Gutenberg License is online at {url}.",
        "pg_thanks": "Thank you to the volunteers who transcribed and proofread this text.",
        "pg_licence": "The Project Gutenberg License",
        "moved": "Kept on pages of their own: {pages}.",
        "moved_gutenberg": "the Project Gutenberg credits, after the cover",
        "moved_licence": "the Project Gutenberg License, at the end of the book",
        "cover_credit": "Cover image: {work}{artist}, {licence}. Source: {url}",
        "cover_text": "Cover: typographic, generated for this edition.",
        "cover_alt": "Cover of {title} by {author}",
        "cover_alt_art": ", with the image “{work}” by {artist}",
        "colophon_text": (
            "This edition was made with gutenpub from the plain-text file published by Project "
            "Gutenberg{ebook}. The text was not edited: hard-wrapped lines were joined into paragraphs, "
            "headings were rebuilt, and the following deliberate changes were made."
        ),
        "removals": "Removed from the source ({count} passages, {lines} non-blank lines):",
        "typography": "Typography profile “{name}”: {changes}.",
        "web_links": "Links to pages outside the book point to the web.",
    },
    "fr": {
        "cover": "Couverture",
        "title_page": "Page de titre",
        "rights": "Droits",
        "contents": "Table des matières",
        "colophon": "À propos de cette édition",
        "by": "par",
        "previous": "Précédent",
        "next": "Suivant",
        "landmarks": "Repères",
        "start": "Début du livre",
        "gutenberg": "Livre numérique Project Gutenberg no {id}",
        "rights_text": (
            "Le texte de ce livre est dans le domaine public aux États-Unis. Il provient du "
            "Project Gutenberg{ebook}.",
            "Ceci n’est pas une édition officielle du Project Gutenberg : la mise en page a été refaite "
            "pour les liseuses. Édition pour lecture personnelle.",
        ),
        "pg_page": "Project Gutenberg",
        "pg_lead": "Ce livre provient du Project Gutenberg, la plus ancienne bibliothèque numérique, "
                   "faite par des bénévoles.",
        "pg_fields": {
            "title": "Titre", "author": "Auteur", "translator": "Traduction", "editor": "Édition",
            "illustrator": "Illustrations", "original publication": "Publication originale",
            "release date": "Date de publication", "updated": "Dernière mise à jour", "ebook": "Livre numérique",
            "credits": "Réalisation",
        },
        "pg_licence_link": "La licence complète du Project Gutenberg figure à la fin de ce livre.",
        "pg_licence_online": "La licence complète du Project Gutenberg est en ligne : {url}.",
        "pg_thanks": "Merci aux bénévoles qui ont transcrit et relu ce texte.",
        "pg_licence": "Licence du Project Gutenberg",
        "moved": "Conservés sur des pages à part : {pages}.",
        "moved_gutenberg": "les crédits du Project Gutenberg, après la couverture",
        "moved_licence": "la licence du Project Gutenberg, à la fin du livre",
        "cover_credit": "Image de couverture : {work}{artist}, {licence}. Source : {url}",
        "cover_text": "Couverture typographique, créée pour cette édition.",
        "cover_alt": "Couverture de {title}, de {author}",
        "cover_alt_art": ", avec l’image « {work} » de {artist}",
        "colophon_text": (
            "Cette édition a été réalisée avec gutenpub à partir du fichier texte publié par le "
            "Project Gutenberg{ebook}. Le texte n’a pas été modifié : les lignes coupées ont été "
            "réunies en paragraphes, les titres reconstruits, et les changements suivants ont été faits."
        ),
        "removals": "Retiré de la source ({count} passages, {lines} lignes non vides) :",
        "typography": "Profil typographique « {name} » : {changes}.",
        "web_links": "Les liens vers des pages extérieures au livre mènent au web.",
    },
}

EPUB_TYPES = {
    "title": "titlepage",
    "dedication": "dedication",
    "epigraph": "epigraph",
    "foreword": "foreword",
    "preface": "preface",
    "introduction": "introduction",
    "prologue": "prologue",
    "epilogue": "epilogue",
    "afterword": "afterword",
    "appendix": "appendix",
    "notes": "endnotes",
    "glossary": "glossary",
}


def strings_for(language: str) -> dict:
    return STRINGS["fr"] if language.lower().startswith("fr") else STRINGS["en"]


# --------------------------------------------------------------------------- inline


def inline(text: str) -> str:
    """Escape text and turn emphasis markers into <i> elements."""
    return html.escape(text, quote=False).replace(EM_OPEN, "<i>").replace(EM_CLOSE, "</i>")


def attr(text: str) -> str:
    return html.escape(text, quote=True)


def render_row(row: str) -> str:
    indent = len(row) - len(row.lstrip(" "))
    return "&#160;" * indent + inline(row.lstrip(" "))


LEAD_MIN_CHARS = 12  # the small-caps lead-in covers the first words up to about this length
LEAD_MAX_WORDS = 4


def lead_in(text: str) -> tuple[str, str]:
    """Split a chapter's first paragraph into (lead-in words, rest) for small caps.

    Never cuts inside emphasis: words carrying an emphasis marker end the lead-in.
    """
    words = text.split(" ")
    lead: list[str] = []
    for word in words[:LEAD_MAX_WORDS]:
        if EM_OPEN in word or EM_CLOSE in word:
            break
        lead.append(word)
        if len(" ".join(lead)) >= LEAD_MIN_CHARS and any(c.isalpha() for c in word):
            break
    if len(lead) == len(words):
        lead = lead[:-1]  # never the whole paragraph
    if not any(c.isalpha() for c in " ".join(lead)):
        return "", text
    return " ".join(lead), text[len(" ".join(lead)):]


def paragraph_html(text: str, first: bool = False, lead: bool = False) -> str:
    css = ' class="first"' if first else ""
    if lead:
        head, rest = lead_in(text)
        if head:
            return f'<p{css}><span class="lead">{inline(head)}</span>{inline(rest)}</p>'
    return f"<p{css}>{inline(text)}</p>"


def render_block(block: Block) -> str:
    if isinstance(block, Paragraph):
        return paragraph_html(block.text)
    if isinstance(block, Caption):
        return f'<p class="caption">{inline(block.text)}</p>'
    if isinstance(block, Break):
        return '<hr class="break"/>'
    if isinstance(block, LineBlock):
        if block.kind == "quote":
            inner = "".join(f"<p>{inline(r)}</p>" for r in block.rows if r)
            return f'<blockquote class="quote">{inner}</blockquote>'
        if block.kind == "preformatted":
            return '<pre class="preformatted">' + "\n".join(inline(r) for r in block.rows) + "</pre>"
        stanzas: list[list[str]] = [[]]
        for row in block.rows:
            if row:
                stanzas[-1].append(render_row(row))
            elif stanzas[-1]:
                stanzas.append([])
        inner = "".join(f'<p class="stanza">{"<br/>".join(rows)}</p>' for rows in stanzas if rows)
        return f'<div class="{block.kind}">{inner}</div>'
    raise TypeError(type(block))


def render_blocks(blocks: list[Block], lead: bool = False) -> str:
    """Book paragraphs: no indent at the start of a page or after a break or caption;
    with `lead`, the first paragraph opens with small caps."""
    out: list[str] = []
    opening = True
    for block in blocks:
        if isinstance(block, Paragraph):
            out.append(paragraph_html(block.text, first=opening, lead=lead))
            lead = False
            opening = False
        else:
            out.append(render_block(block))
            opening = isinstance(block, Break | Caption)
    return "\n".join(out)


def heading_html(section: Section, tag: str = "h1") -> str:
    if section.label and section.title:
        inner = f'<span class="label">{inline(section.label)}</span> <span class="title">{inline(section.title)}</span>'
        return f"<{tag}>{inner}</{tag}>"
    if section.label or section.title:
        return f'<{tag} class="single">{inline(section.label or section.title or "")}</{tag}>'
    return ""


# --------------------------------------------------------------------------- Project Gutenberg

ENGLISH = ' lang="en" xml:lang="en"'  # the notice and licence keep Project Gutenberg's English wording


def _linked(text: str, phrase: str, href: str) -> str:
    """Escape `text` and link the first occurrence of `phrase`."""
    before, found, after = text.partition(phrase)
    if not found:
        return inline(text)
    return f'{inline(before)}<a href="{attr(href)}">{inline(phrase)}</a>{inline(after)}'


def gutenberg_page_body(pg: GutenbergMatter, meta, s: dict, licence_href: str | None) -> str:
    """Page 2: who made the text, and the licence sentence of paragraph 1.E.1, word for word."""
    labels = s["pg_fields"]
    rows = [("title", inline(meta.title)), ("author", inline(meta.author))]
    rows += [(key, inline(pg.fields[key])) for key in SHOWN_FIELDS if key in pg.fields and key != "updated"]
    if "updated" in pg.fields:
        at = next((i for i, (k, _) in enumerate(rows) if k == "release date"), len(rows) - 1) + 1
        rows.insert(at, ("updated", inline(pg.fields["updated"])))
    if meta.gutenberg_id:
        url = f"https://www.gutenberg.org/ebooks/{meta.gutenberg_id}"
        at = next((i for i, (k, _) in enumerate(rows) if k == "credits"), len(rows))
        rows.insert(at, ("ebook", f'<a href="{attr(url)}">#{meta.gutenberg_id}</a>'))
    fields = "".join(f"<dt>{inline(labels[k])}</dt><dd>{v}</dd>" for k, v in rows)
    notice = _linked(pg.use_notice, "Project Gutenberg License", licence_href or LICENCE_URL)
    notice = notice.replace("www.gutenberg.org.", '<a href="https://www.gutenberg.org/">www.gutenberg.org</a>.', 1)
    where = s["pg_licence_link"] if licence_href else s["pg_licence_online"].format(url=LICENCE_URL)
    if licence_href:
        where = f'<a href="{attr(licence_href)}">{inline(where)}</a>'
    else:
        where = inline(where)
    return "\n".join([
        f"<h1>{inline(s['pg_page'])}</h1>",
        f"<p>{inline(s['pg_lead'])}</p>",
        f'<dl class="pg-fields">{fields}</dl>',
        f'<blockquote class="pg-notice"{ENGLISH}><p>{notice}</p></blockquote>',
        f"<p>{where}</p>",
        f'<p class="thanks">{inline(s["pg_thanks"])}</p>',
    ])


def licence_page_body(pg: GutenbergMatter, s: dict) -> str:
    """The licence as the source gives it: paragraphs joined, wording untouched."""
    out = []
    for block in pg.licence:
        if block.kind == "heading":
            out.append("<h2>" + "<br/>".join(inline(t) for t in block.text.split("\n")) + "</h2>")
        elif block.kind == "quote":
            out.append(f"<blockquote><p>{inline(block.text)}</p></blockquote>")
        else:
            out.append(f"<p>{inline(block.text)}</p>")
    return f"<h1>{inline(s['pg_licence'])}</h1>\n<div class=\"licence-text\"{ENGLISH}>\n" + "\n".join(out) + "\n</div>"


# --------------------------------------------------------------------------- pages


@dataclass
class Page:
    id: str
    title: str
    body: str
    epub_type: str | None = None
    body_class: str | None = None
    nav_label: str | None = None
    landmark: str | None = None
    properties: tuple[str, ...] = ()
    stylesheet: str = "book.css"
    matter: str | None = None  # frontmatter, bodymatter or backmatter (on <body>)


@dataclass
class NavEntry:
    label: str
    page: str
    children: list[NavEntry] = field(default_factory=list)


@dataclass
class Rendered:
    pages: list[Page]
    toc: list[NavEntry]


def section_page_id(section: Section, counters: dict[str, int]) -> str:
    key = {"preamble": "front", "section": section.placement, "work": "work", "part": "part", "chapter": "chapter"}[
        section.level
    ]
    counters[key] = counters.get(key, 0) + 1
    return f"{key}-{counters[key]:03d}"


def render_book(
    config: BookConfig,
    content: BookContent,
    link: Callable[[str], str],
    cover_href: str,
) -> Rendered:
    """All pages in reading order, plus the navigation tree."""
    meta = config.meta
    s = strings_for(meta.language)
    ebook = f" (eBook #{meta.gutenberg_id}, https://www.gutenberg.org/ebooks/{meta.gutenberg_id})" if meta.gutenberg_id else ""
    pages: list[Page] = []
    toc: list[NavEntry] = []
    counters: dict[str, int] = {}

    # Cover: full-page SVG so it scales on every reader, with a text alternative.
    w, h = COVER_SIZE
    cover_alt = s["cover_alt"].format(title=meta.title, author=meta.author)
    if config.cover.mode == "image" and config.cover.artwork_title:
        cover_alt += s["cover_alt_art"].format(work=config.cover.artwork_title, artist=config.cover.artist or "")
    pages.append(
        Page(
            id="cover",
            title=s["cover"],
            epub_type="cover",
            body_class="cover",
            landmark="cover",
            properties=("svg",),
            stylesheet="cover.css",
            body=(
                f'<div class="cover"><svg xmlns="http://www.w3.org/2000/svg" '
                f'xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%" '
                f'viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid meet" role="img" '
                f'aria-label="{attr(cover_alt)}"><title>{inline(cover_alt)}</title>'
                f'<image width="{w}" height="{h}" xlink:href="{attr(cover_href)}"/></svg></div>'
            ),
        )
    )

    pg = content.gutenberg
    licence_href = link("licence") if pg and pg.licence else None
    if pg:
        pages.append(Page(id="gutenberg", title=s["pg_page"], epub_type="credits", body_class="gutenberg",
                          body=gutenberg_page_body(pg, meta, s, licence_href)))

    title_lines = [f'<h1 class="book-title">{inline(meta.title)}</h1>']
    if meta.subtitle:
        title_lines.append(f'<p class="subtitle">{inline(meta.subtitle)}</p>')
    title_lines.append(f'<p class="author">{inline(meta.author)}</p>')
    if meta.gutenberg_id:
        title_lines.append(f'<p class="source">{inline(s["gutenberg"].format(id=meta.gutenberg_id))}</p>')
    pages.append(Page(id="title", title=meta.title, epub_type="titlepage", body_class="titlepage",
                      body="\n".join(title_lines)))

    cover = config.cover
    if cover.mode == "image":
        credit = s["cover_credit"].format(
            work=f"“{cover.artwork_title}”, " if cover.artwork_title else "",
            artist=cover.artist or "",
            licence=cover.licence or "",
            url=cover.source_url or "",
        )
    else:
        credit = s["cover_text"]
    rights = [f"<p>{inline(t.format(ebook=ebook))}</p>" for t in s["rights_text"]]
    rights.append(f'<p class="credit">{inline(credit)}</p>')
    pages.append(Page(id="rights", title=s["rights"], epub_type="copyright-page", body_class="rights",
                      body="\n".join(rights)))

    contents_index = len(pages)
    pages.append(Page(id="contents", title=s["contents"], epub_type="toc", landmark="toc", body=""))

    def add_section(section: Section, entries: list[NavEntry]) -> None:
        page_id = section_page_id(section, counters)
        epub_type = {"work": "part", "part": "part", "chapter": "chapter"}.get(section.level)
        if section.level in ("section", "preamble"):
            epub_type = EPUB_TYPES.get(section.kind or "")
        byline = f'<p class="author">{inline(section.author)}</p>\n' if section.author else ""
        heading = heading_html(section)
        body = heading + "\n" + byline + render_blocks(section.blocks, lead=bool(heading))
        label = section.heading
        pages.append(
            Page(
                id=page_id,
                title=label or meta.title,
                epub_type=epub_type,
                body_class=section.level if section.level in ("part", "work") else "opening" if heading else None,
                body=body.strip(),
            )
        )
        entry = NavEntry(label or meta.title, page_id) if label or section.level != "preamble" else None
        children_target = entry.children if entry else entries
        if entry:
            entries.append(entry)
        for child in section.children:
            add_section(child, children_target)

    for section in content.front:
        add_section(section, toc)
    body_start = len(pages)
    for work in content.works:
        if work.implicit:
            if work.blocks or not work.children:
                page_id = section_page_id(work, counters)
                pages.append(Page(id=page_id, title=meta.title, body=render_blocks(work.blocks)))
                toc.append(NavEntry(meta.title, page_id))
            for child in work.children:
                add_section(child, toc)
        else:
            add_section(work, toc)
    if len(pages) > body_start:
        pages[body_start].landmark = "bodymatter"
    back_start = len(pages)
    for section in content.back:
        add_section(section, toc)

    if pg and pg.licence:
        pages.append(Page(id="licence", title=s["pg_licence"], body_class="licence",
                          body=licence_page_body(pg, s)))
        toc.append(NavEntry(s["pg_licence"], "licence"))

    # Colophon.
    profile = PROFILES[config.typography_profile]
    removed = [r for r in content.removals if not r.moved_to]
    removed_lines = sum(r.count for r in removed)
    colophon = [f"<p>{inline(s['colophon_text'].format(ebook=ebook))}</p>"]
    moved = [s[f"moved_{r.moved_to}"] for r in content.removals if r.moved_to]
    if moved:
        colophon.append(f"<p>{inline(s['moved'].format(pages='; '.join(moved)))}</p>")
    colophon.append(f"<p>{inline(s['removals'].format(count=len(removed), lines=removed_lines))}</p>")
    reasons: dict[str, int] = {}
    for removal in removed:
        reasons[removal.reason] = reasons.get(removal.reason, 0) + removal.count
    colophon.append("<ul>" + "".join(f"<li>{inline(r)} ({n})</li>" for r, n in reasons.items()) + "</ul>")
    colophon.append(
        f"<p>{inline(s['typography'].format(name=profile.name, changes='; '.join(profile.character_changes)))}</p>"
    )
    colophon.append(f'<p class="credit">{inline(credit)}</p>')
    colophon.append(f"<p>{inline(s['web_links'])}</p>")
    pages.append(Page(id="colophon", title=s["colophon"], epub_type="colophon", body_class="colophon",
                      body=f"<h1>{inline(s['colophon'])}</h1>\n" + "\n".join(colophon)))
    toc.append(NavEntry(s["colophon"], "colophon"))

    # Short contents page, from the same tree as the reader menu.
    def contents_list(entries: list[NavEntry]) -> str:
        items = []
        for entry in entries:
            sub = contents_list(entry.children) if entry.children else ""
            items.append(f'<li><a href="{attr(link(entry.page))}">{inline(entry.label)}</a>{sub}</li>')
        return "<ol>" + "".join(items) + "</ol>"

    pages[contents_index].body = f"<h1>{inline(s['contents'])}</h1>\n<nav class=\"contents\">{contents_list(toc)}</nav>"
    for index, page in enumerate(pages):
        page.matter = "frontmatter" if index < body_start else "bodymatter" if index < back_start else "backmatter"
    return Rendered(pages=pages, toc=toc)


# --------------------------------------------------------------------------- documents


def xhtml_document(page: Page, language: str, css_prefix: str, extra_head: str = "", browse: str = "") -> str:
    lang = attr(language)
    epub_type = f' epub:type="{page.epub_type}"' if page.epub_type else ""
    body_class = f' class="{page.body_class}"' if page.body_class else ""
    body_class += f' epub:type="{page.matter}"' if page.matter else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        f"<title>{inline(page.title)}</title>\n"
        f'<link rel="stylesheet" type="text/css" href="{css_prefix}{page.stylesheet}"/>\n'
        f"{extra_head}"
        "</head>\n"
        f"<body{body_class}>\n"
        f"<section{epub_type}>\n{page.body}\n</section>\n"
        f"{browse}"
        "</body>\n"
        "</html>\n"
    )
