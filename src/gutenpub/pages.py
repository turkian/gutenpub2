"""Render the cleaned book into the XHTML pages of the EPUB.

Pages are produced in reading order (the EPUB spine): cover, Project Gutenberg credits,
title page, rights page, contents, front matter, body (work/part divider pages only for
explicit levels, then chapters), back matter, Project Gutenberg licence, colophon. Internal
links are made by a `link` function given by the caller. Block-level markup comes from
`gutenpub.html`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from gutenpub.blocks import BookContent, Section
from gutenpub.config import BookConfig, Meta
from gutenpub.gutenberg import LICENCE_URL, SHOWN_FIELDS, SITE_URL, GutenbergMatter, ebook_url
from gutenpub.html import COVER_SIZE, EPUB_TYPES, attr, heading_html, inline, render_blocks
from gutenpub.strings import Strings, strings_for
from gutenpub.typography import PROFILES

ENGLISH = ' lang="en" xml:lang="en"'  # the notice and licence keep Project Gutenberg's English wording


def _linked(text: str, phrase: str, href: str) -> str:
    """Escape `text` and link the first occurrence of `phrase`."""
    before, found, after = text.partition(phrase)
    if not found:
        return inline(text)
    return f'{inline(before)}<a href="{attr(href)}">{inline(phrase)}</a>{inline(after)}'


def gutenberg_page_body(pg: GutenbergMatter, meta: Meta, s: Strings, licence_href: str | None) -> str:
    """Page 2: who made the text, and the licence sentence of paragraph 1.E.1, word for word."""
    labels = s["pg_fields"]
    rows = [("title", inline(meta.title)), ("author", inline(meta.author))]
    rows += [(key, inline(pg.fields[key])) for key in SHOWN_FIELDS if key in pg.fields and key != "updated"]
    if "updated" in pg.fields:
        at = next((i for i, (k, _) in enumerate(rows) if k == "release date"), len(rows) - 1) + 1
        rows.insert(at, ("updated", inline(pg.fields["updated"])))
    if meta.gutenberg_id:
        url = ebook_url(meta.gutenberg_id)
        at = next((i for i, (k, _) in enumerate(rows) if k == "credits"), len(rows))
        rows.insert(at, ("ebook", f'<a href="{attr(url)}">#{meta.gutenberg_id}</a>'))
    fields = "".join(f"<dt>{inline(labels[k])}</dt><dd>{v}</dd>" for k, v in rows)
    notice = _linked(pg.use_notice, "Project Gutenberg License", licence_href or LICENCE_URL)
    notice = notice.replace("www.gutenberg.org.", f'<a href="{SITE_URL}">www.gutenberg.org</a>.', 1)
    if licence_href:
        where = f'<a href="{attr(licence_href)}">{inline(s["pg_licence_link"])}</a>'
    else:
        where = inline(s["pg_licence_online"].format(url=LICENCE_URL))
    return "\n".join(
        [
            f"<h1>{inline(s['pg_page'])}</h1>",
            f"<p>{inline(s['pg_lead'])}</p>",
            f'<dl class="pg-fields">{fields}</dl>',
            f'<blockquote class="pg-notice"{ENGLISH}><p>{notice}</p></blockquote>',
            f"<p>{where}</p>",
            f'<p class="thanks">{inline(s["pg_thanks"])}</p>',
        ]
    )


def licence_page_body(pg: GutenbergMatter, s: Strings) -> str:
    """The licence as the source gives it: paragraphs joined, wording untouched."""
    out: list[str] = []
    for block in pg.licence:
        if block.kind == "heading":
            out.append("<h2>" + "<br/>".join(inline(t) for t in block.text.split("\n")) + "</h2>")
        elif block.kind == "quote":
            out.append(f"<blockquote><p>{inline(block.text)}</p></blockquote>")
        else:
            out.append(f"<p>{inline(block.text)}</p>")
    return (
        f'<h1>{inline(s["pg_licence"])}</h1>\n<div class="licence-text"{ENGLISH}>\n'
        + "\n".join(out)
        + "\n</div>"
    )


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
    key = {
        "preamble": "front",
        "section": section.placement,
        "work": "work",
        "part": "part",
        "chapter": "chapter",
    }[section.level]
    counters[key] = counters.get(key, 0) + 1
    return f"{key}-{counters[key]:03d}"


class _BookRenderer:
    """Builds the pages in reading order; each `add_*` method appends one page (or a subtree)."""

    def __init__(self, config: BookConfig, content: BookContent, link: Callable[[str], str]) -> None:
        self.config = config
        self.content = content
        self.link = link
        self.meta = config.meta
        self.s = strings_for(config.meta.language)
        gutenberg_id = self.meta.gutenberg_id
        self.ebook = f" (eBook #{gutenberg_id}, {ebook_url(gutenberg_id)})" if gutenberg_id else ""
        self.pages: list[Page] = []
        self.toc: list[NavEntry] = []
        self.counters: dict[str, int] = {}

    def render(self, cover_href: str) -> Rendered:
        pg = self.content.gutenberg
        self.add_cover(cover_href)
        if pg:
            self.add_gutenberg(pg)
        self.add_title_page()
        self.add_rights()
        contents_index = len(self.pages)
        self.pages.append(
            Page(id="contents", title=self.s["contents"], epub_type="toc", landmark="toc", body="")
        )
        for section in self.content.front:
            self.add_section(section, self.toc)
        body_start = len(self.pages)
        self.add_works()
        if len(self.pages) > body_start:
            self.pages[body_start].landmark = "bodymatter"
        back_start = len(self.pages)
        for section in self.content.back:
            self.add_section(section, self.toc)
        if pg and pg.licence:
            self.add_licence(pg)
        self.add_colophon()
        contents = self.contents_list(self.toc)
        self.pages[
            contents_index
        ].body = f'<h1>{inline(self.s["contents"])}</h1>\n<nav class="contents">{contents}</nav>'
        for index, page in enumerate(self.pages):
            page.matter = (
                "frontmatter" if index < body_start else "bodymatter" if index < back_start else "backmatter"
            )
        return Rendered(pages=self.pages, toc=self.toc)

    @property
    def cover_credit(self) -> str:
        cover = self.config.cover
        if cover.mode != "image":
            return str(self.s["cover_text"])
        return str(
            self.s["cover_credit"].format(
                work=f"“{cover.artwork_title}”, " if cover.artwork_title else "",
                artist=cover.artist or "",
                licence=cover.licence or "",
                url=cover.source_url or "",
            )
        )

    def add_cover(self, cover_href: str) -> None:
        """A full-page SVG so it scales on every reader, with a text alternative."""
        s, meta, cover = self.s, self.meta, self.config.cover
        w, h = COVER_SIZE
        cover_alt = s["cover_alt"].format(title=meta.title, author=meta.author)
        if cover.mode == "image" and cover.artwork_title:
            cover_alt += s["cover_alt_art"].format(work=cover.artwork_title, artist=cover.artist or "")
        self.pages.append(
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

    def add_gutenberg(self, pg: GutenbergMatter) -> None:
        licence_href = self.link("licence") if pg.licence else None
        self.pages.append(
            Page(
                id="gutenberg",
                title=self.s["pg_page"],
                epub_type="credits",
                body_class="gutenberg",
                body=gutenberg_page_body(pg, self.meta, self.s, licence_href),
            )
        )

    def add_title_page(self) -> None:
        meta = self.meta
        lines = [f'<h1 class="book-title">{inline(meta.title)}</h1>']
        if meta.subtitle:
            lines.append(f'<p class="subtitle">{inline(meta.subtitle)}</p>')
        lines.append(f'<p class="author">{inline(meta.author)}</p>')
        if meta.gutenberg_id:
            lines.append(f'<p class="source">{inline(self.s["gutenberg"].format(id=meta.gutenberg_id))}</p>')
        self.pages.append(
            Page(
                id="title",
                title=meta.title,
                epub_type="titlepage",
                body_class="titlepage",
                body="\n".join(lines),
            )
        )

    def add_rights(self) -> None:
        rights = [f"<p>{inline(t.format(ebook=self.ebook))}</p>" for t in self.s["rights_text"]]
        rights.append(f'<p class="credit">{inline(self.cover_credit)}</p>')
        self.pages.append(
            Page(
                id="rights",
                title=self.s["rights"],
                epub_type="copyright-page",
                body_class="rights",
                body="\n".join(rights),
            )
        )

    def add_section(self, section: Section, entries: list[NavEntry]) -> None:
        """A section's page, its contents entry, then its children's, recursively."""
        page_id = section_page_id(section, self.counters)
        epub_type = {"work": "part", "part": "part", "chapter": "chapter"}.get(section.level)
        if section.level in ("section", "preamble"):
            epub_type = EPUB_TYPES.get(section.kind or "")
        byline = f'<p class="author">{inline(section.author)}</p>\n' if section.author else ""
        heading = heading_html(section)
        body = heading + "\n" + byline + render_blocks(section.blocks, lead=bool(heading))
        label = section.heading
        if section.level in ("part", "work"):
            body_class: str | None = section.level
        else:
            body_class = "opening" if heading else None
        self.pages.append(
            Page(
                id=page_id,
                title=label or self.meta.title,
                epub_type=epub_type,
                body_class=body_class,
                body=body.strip(),
            )
        )
        children_target = entries
        if label or section.level != "preamble":
            entry = NavEntry(label or self.meta.title, page_id)
            entries.append(entry)
            children_target = entry.children
        for child in section.children:
            self.add_section(child, children_target)

    def add_works(self) -> None:
        """The body. An implicit (untitled) work has no page of its own unless it holds text."""
        for work in self.content.works:
            if not work.implicit:
                self.add_section(work, self.toc)
                continue
            if work.blocks or not work.children:
                page_id = section_page_id(work, self.counters)
                self.pages.append(Page(id=page_id, title=self.meta.title, body=render_blocks(work.blocks)))
                self.toc.append(NavEntry(self.meta.title, page_id))
            for child in work.children:
                self.add_section(child, self.toc)

    def add_licence(self, pg: GutenbergMatter) -> None:
        self.pages.append(
            Page(
                id="licence",
                title=self.s["pg_licence"],
                body_class="licence",
                body=licence_page_body(pg, self.s),
            )
        )
        self.toc.append(NavEntry(self.s["pg_licence"], "licence"))

    def add_colophon(self) -> None:
        """What this edition changed: pages moved, passages removed, typography applied."""
        s = self.s
        profile = PROFILES[self.config.typography_profile]
        removals = self.content.removals
        removed = [r for r in removals if not r.moved_to]
        colophon = [f"<p>{inline(s['colophon_text'].format(ebook=self.ebook))}</p>"]
        moved = [s[f"moved_{r.moved_to}"] for r in removals if r.moved_to]
        if moved:
            colophon.append(f"<p>{inline(s['moved'].format(pages='; '.join(moved)))}</p>")
        removed_lines = sum(r.count for r in removed)
        colophon.append(f"<p>{inline(s['removals'].format(count=len(removed), lines=removed_lines))}</p>")
        reasons: dict[str, int] = {}
        for removal in removed:
            reasons[removal.reason] = reasons.get(removal.reason, 0) + removal.count
        colophon.append("<ul>" + "".join(f"<li>{inline(r)} ({n})</li>" for r, n in reasons.items()) + "</ul>")
        changes = "; ".join(profile.character_changes)
        colophon.append(f"<p>{inline(s['typography'].format(name=profile.name, changes=changes))}</p>")
        colophon.append(f'<p class="credit">{inline(self.cover_credit)}</p>')
        colophon.append(f"<p>{inline(s['web_links'])}</p>")
        self.pages.append(
            Page(
                id="colophon",
                title=s["colophon"],
                epub_type="colophon",
                body_class="colophon",
                body=f"<h1>{inline(s['colophon'])}</h1>\n" + "\n".join(colophon),
            )
        )
        self.toc.append(NavEntry(s["colophon"], "colophon"))

    def contents_list(self, entries: list[NavEntry]) -> str:
        """The short contents page, from the same tree as the reader menu."""
        items = []
        for entry in entries:
            sub = self.contents_list(entry.children) if entry.children else ""
            items.append(f'<li><a href="{attr(self.link(entry.page))}">{inline(entry.label)}</a>{sub}</li>')
        return "<ol>" + "".join(items) + "</ol>"


def render_book(
    config: BookConfig,
    content: BookContent,
    link: Callable[[str], str],
    cover_href: str,
) -> Rendered:
    """All pages in reading order, plus the navigation tree."""
    return _BookRenderer(config, content, link).render(cover_href)


def xhtml_document(page: Page, language: str, css_prefix: str) -> str:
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
        "</head>\n"
        f"<body{body_class}>\n"
        f"<section{epub_type}>\n{page.body}\n</section>\n"
        "</body>\n"
        "</html>\n"
    )
