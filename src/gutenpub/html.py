"""XHTML fragments for the cleaned book: inline text, paragraphs, line blocks, headings.

Everything here escapes its input and returns markup for one block or heading; the pages
that hold them are assembled in `gutenpub.pages`.
"""

from __future__ import annotations

import html
from typing import assert_never

from gutenpub.blocks import (
    EM_CLOSE,
    EM_OPEN,
    Block,
    Break,
    Caption,
    LineBlock,
    Paragraph,
    Section,
)

COVER_SIZE = (1600, 2560)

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
    return " ".join(lead), text[len(" ".join(lead)) :]


def paragraph_html(text: str, first: bool = False, lead: bool = False) -> str:
    css = ' class="first"' if first else ""
    if lead:
        head, rest = lead_in(text)
        if head:
            return f'<p{css}><span class="lead">{inline(head)}</span>{inline(rest)}</p>'
    return f"<p{css}>{inline(text)}</p>"


def _line_block_html(block: LineBlock) -> str:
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


def render_block(block: Block) -> str:
    match block:
        case Paragraph():
            return paragraph_html(block.text)
        case Caption():
            return f'<p class="caption">{inline(block.text)}</p>'
        case Break():
            return '<hr class="break"/>'
        case LineBlock():
            return _line_block_html(block)
        case _:
            assert_never(block)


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
        inner = (
            f'<span class="label">{inline(section.label)}</span> '
            f'<span class="title">{inline(section.title)}</span>'
        )
        return f"<{tag}>{inner}</{tag}>"
    if section.label or section.title:
        return f'<{tag} class="single">{inline(section.label or section.title or "")}</{tag}>'
    return ""


# --------------------------------------------------------------------------- Project Gutenberg


# --------------------------------------------------------------------------- pages


# --------------------------------------------------------------------------- documents
