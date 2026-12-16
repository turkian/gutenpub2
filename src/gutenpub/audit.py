"""Best-practices audit of a built book (design D14).

Two passes, after "EPUB 3 Best Practices" (Garrish & Gylling, O'Reilly 2013) and the
EPUB Accessibility 1.1 discovery metadata:

- `audit_package` reads the EPUB files themselves: package metadata, navigation,
  landmarks, content documents and style sheets. What it finds is a gutenpub fault, not
  a book.yaml one (code `package`): it is reported to the user and never sent to the LLM.
- `audit_content` reads the cleaned book. A finding it is sure of (Project Gutenberg
  text left in the book, a chapter heading left as a paragraph) is an issue the loop
  fixes in book.yaml. A suspicion (a chapter far longer or shorter than the others, a
  transcriber's note) is a hint for the reviewer, who decides.

Both report numbers too (pages, words, contents entries) so the reviewer can judge
whether the book is complete.
"""

from __future__ import annotations

import posixpath
import re
import statistics
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from gutenpub.blocks import BookContent, LineBlock, Paragraph, plain
from gutenpub.gates import GateIssue
from gutenpub.source import Source

OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
XHTML = "http://www.w3.org/1999/xhtml"
OPS = "http://www.idpf.org/2007/ops"
SVG = "http://www.w3.org/2000/svg"
EPUB_TYPE = f"{{{OPS}}}type"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
HEADINGS = {f"{{{XHTML}}}h{n}": n for n in range(1, 7)}
MATTER = {"frontmatter", "bodymatter", "backmatter"}
LANDMARKS = ("cover", "toc", "bodymatter")
ACCESSIBILITY = ("schema:accessMode", "schema:accessModeSufficient", "schema:accessibilityFeature",
                 "schema:accessibilityHazard", "schema:accessibilitySummary")
CSS_RULES = (
    (re.compile(r"position\s*:\s*fixed", re.I), "uses `position: fixed`, which reading systems ignore or break on"),
    (re.compile(r"(?<![-\w])direction\s*:", re.I), "sets `direction`; writing direction belongs in the markup"),
    (re.compile(r"font-size\s*:\s*[\d.]+(px|pt)\b", re.I), "sets an absolute font size; use em so the reader's size applies"),
    (re.compile(r"!important", re.I), "uses `!important`, which overrides the reader's own settings"),
)
WORD = re.compile(r"\w+(?:[’'-]\w+)*")

# Content checks: kept narrow so a correct book never trips them.
GUTENBERG_TEXT = re.compile(
    r"project gutenberg|gutenberg\.org|\*\*\* ?(start|end) of (this|the) project|end of (the )?project gutenberg",
    re.I,
)
HEADING_LEFT = re.compile(
    r"^(chapter|chapitre|part|partie|book|livre|section|act|acte|scene|scène)\s+"
    r"([ivxlcdm]+|\d+|[a-zéèêàû-]+)\s*[.:]?$",
    re.I,
)
BARE_NUMERAL = re.compile(r"^([IVXLC]+|\d{1,3})\.?$")
TRANSCRIBER = re.compile(r"transcriber[’']?s? note|note du transcripteur|note de transcription", re.I)
LONG_CHAPTER_FACTOR = 4
LONG_CHAPTER_MIN_WORDS = 15_000
SHORT_CHAPTER_WORDS = 150
INDENTED_SHARE = 0.25  # above this share of indented paragraphs, indentation is the book's normal style
MAX_INDENTED_HINTS = 8
FULL_LINE = 0.85  # a line this share of the wrap width long was wrapped by the transcriber, not broken


@dataclass
class Audit:
    issues: list[GateIssue] = field(default_factory=list)  # package faults and book faults
    hints: list[str] = field(default_factory=list)  # for the reviewer to judge
    stats: dict = field(default_factory=dict)

    def describe(self) -> list[str]:
        """Numbers and hints, one line each, for the reviewer."""
        lines = [f"{key.replace('_', ' ')}: {value}" for key, value in self.stats.items()]
        return lines + [f"hint: {hint}" for hint in self.hints]


def words(text: str) -> int:
    return len(WORD.findall(text))


def element_text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


# --------------------------------------------------------------------------- package


class _Package:
    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.issues: list[GateIssue] = []

    def fault(self, message: str, severity: str = "error") -> None:
        self.issues.append(GateIssue("package", message, severity))  # type: ignore[arg-type]

    def xml(self, path: str) -> ET.Element | None:
        data = self.files.get(path)
        if data is None:
            self.fault(f"{path} is missing from the EPUB")
            return None
        try:
            return ET.fromstring(data)
        except ET.ParseError as error:
            self.fault(f"{path} is not well-formed XML: {error}")
            return None


def _resolve(base: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href.split("#")[0]))


def audit_package(files: dict[str, bytes]) -> Audit:
    """Check the EPUB files (path -> bytes) against the best practices gutenpub follows."""
    pkg = _Package(files)
    audit = Audit()
    container = pkg.xml("META-INF/container.xml")
    rootfile = container.find(".//{*}rootfile") if container is not None else None
    opf_path = rootfile.get("full-path") if rootfile is not None else None
    opf = pkg.xml(opf_path) if opf_path else None
    if opf is None:
        audit.issues = pkg.issues
        return audit

    # Package metadata.
    metadata = opf.find(f"{{{OPF}}}metadata")
    metadata = metadata if metadata is not None else ET.Element("metadata")
    dc = {name: [e for e in metadata.findall(f"{{{DC}}}{name}") if (e.text or "").strip()]
          for name in ("identifier", "title", "language", "creator", "source")}
    metas = metadata.findall(f"{{{OPF}}}meta")
    properties = {m.get("property") for m in metas if m.get("property")}
    unique = opf.get("unique-identifier")
    if not any(e.get("id") == unique for e in dc["identifier"]):
        pkg.fault("the package has no dc:identifier matching its unique-identifier")
    for name in ("title", "language"):
        if not dc[name]:
            pkg.fault(f"the package has no dc:{name}")
    if "dcterms:modified" not in properties:
        pkg.fault("the package has no dcterms:modified date")
    if not dc["creator"]:
        pkg.fault("the package names no creator (dc:creator)", "warning")
    else:
        roles = {m.get("refines") for m in metas if m.get("property") == "role"}
        if not any(f"#{c.get('id')}" in roles for c in dc["creator"]):
            pkg.fault("dc:creator has no role refinement (marc:relators aut)", "warning")
    if not dc["source"]:
        pkg.fault("the package does not name its source (dc:source)", "warning")
    for name in ACCESSIBILITY:
        if name not in properties:
            pkg.fault(f"the accessibility metadata lacks {name}", "warning")
    language = (dc["language"][0].text or "").strip() if dc["language"] else ""

    # Manifest and spine.
    manifest = {}
    for item in opf.iterfind(f"{{{OPF}}}manifest/{{{OPF}}}item"):
        manifest[item.get("id")] = (_resolve(opf_path, item.get("href", "")), item.get("properties") or "",
                                    item.get("media-type"))
    covers = [href for href, props, _ in manifest.values() if "cover-image" in props.split()]
    if not covers:
        pkg.fault("no manifest item is marked as the cover image (properties=\"cover-image\")")
    if not any(m.get("name") == "cover" for m in metas):
        pkg.fault("no <meta name=\"cover\"> for EPUB 2 reading systems", "warning")
    spine = [manifest[ref.get("idref")][0] for ref in opf.iterfind(f"{{{OPF}}}spine/{{{OPF}}}itemref")
             if ref.get("idref") in manifest]
    order = {href: index for index, href in enumerate(spine)}
    navs = [href for href, props, _ in manifest.values() if "nav" in props.split()]

    # Navigation document: a complete table of contents in reading order, and landmarks.
    toc_targets: list[str] = []
    toc_entries = depth = 0
    if not navs:
        pkg.fault("the package has no navigation document")
    else:
        nav = pkg.xml(navs[0])
        if nav is not None:
            by_type = {n.get(EPUB_TYPE): n for n in nav.iter(f"{{{XHTML}}}nav")}
            toc = by_type.get("toc")
            if toc is None or toc.find(f".//{{{XHTML}}}a") is None:
                pkg.fault("the navigation document has no table of contents")
            else:
                def walk(ol: ET.Element, level: int) -> None:
                    nonlocal toc_entries, depth
                    depth = max(depth, level)
                    for li in ol.findall(f"{{{XHTML}}}li"):
                        link = li.find(f"{{{XHTML}}}a")
                        if link is not None:
                            toc_entries += 1
                            if not element_text(link):
                                pkg.fault("a contents entry has no label")
                            toc_targets.append(_resolve(navs[0], link.get("href", "")))
                        for sub in li.findall(f"{{{XHTML}}}ol"):
                            walk(sub, level + 1)

                for ol in toc.findall(f"{{{XHTML}}}ol"):
                    walk(ol, 1)
                missing = [t for t in toc_targets if t not in order]
                if missing:
                    pkg.fault(f"contents entries point outside the reading order: {', '.join(missing[:3])}")
                positions = [order[t] for t in toc_targets if t in order]
                if any(b < a for a, b in zip(positions, positions[1:], strict=False)):
                    pkg.fault("the table of contents does not follow the reading order")
            marks = by_type.get("landmarks")
            found = {a.get(EPUB_TYPE) for a in marks.iter(f"{{{XHTML}}}a")} if marks is not None else set()
            for landmark in LANDMARKS:
                if landmark not in found:
                    pkg.fault(f"the landmarks do not point at the {landmark}", "warning")

    # Content documents.
    matter_words = {name: 0 for name in MATTER}
    for href in spine:
        if not href.endswith((".xhtml", ".html")):
            continue
        doc = pkg.xml(href)
        if doc is None:
            continue
        name = posixpath.basename(href)
        if not language or doc.get(XML_LANG) != language or doc.get("lang") != language:
            pkg.fault(f"{name} does not declare the book language in both xml:lang and lang")
        title = doc.find(f"{{{XHTML}}}head/{{{XHTML}}}title")
        if title is None or not element_text(title):
            pkg.fault(f"{name} has no <title>")
        body = doc.find(f"{{{XHTML}}}body")
        if body is None:
            pkg.fault(f"{name} has no body")
            continue
        matter = body.get(EPUB_TYPE)
        if matter not in MATTER:
            pkg.fault(f"{name} does not say whether it is front, body or back matter (epub:type on <body>)",
                      "warning")
        else:
            matter_words[matter] += words(element_text(body))
        if any(e.get("style") is not None for e in doc.iter()):
            pkg.fault(f"{name} has inline style attributes; styles belong in the style sheet")
        for img in doc.iter(f"{{{XHTML}}}img"):
            if img.get("alt") is None:
                pkg.fault(f"{name} has an image without alt text")
        for svg in doc.iter(f"{{{SVG}}}svg"):
            if svg.find(f"{{{SVG}}}title") is None and not svg.get("aria-label"):
                pkg.fault(f"{name} has an SVG image without a title or aria-label")
        previous = 0
        siblings_headings = False
        for parent in doc.iter():
            kids = list(parent)
            if any(a.tag in HEADINGS and b.tag in HEADINGS for a, b in zip(kids, kids[1:], strict=False)):
                siblings_headings = True
        for element in doc.iter():
            level = HEADINGS.get(element.tag)
            if level is None:
                continue
            if previous and level > previous + 1:
                pkg.fault(f"{name} skips a heading level (h{previous} then h{level})")
            previous = level
        if siblings_headings:
            pkg.fault(f"{name} splits one heading over several heading elements")
        has_heading = any(e.tag == f"{{{XHTML}}}h1" for e in body.iter())
        if (has_heading and matter in ("bodymatter", "backmatter") and toc_targets
                and href not in toc_targets):
            pkg.fault(f"{name} has a heading but is not in the table of contents")

    # Style sheets.
    for href, _, media in manifest.values():
        if media != "text/css" or href not in files:
            continue
        css = files[href].decode("utf-8", "replace")
        for rule, why in CSS_RULES:
            if rule.search(css):
                pkg.fault(f"{posixpath.basename(href)} {why}", "warning")

    audit.issues = pkg.issues
    audit.stats = {
        "reading_order_pages": len(spine),
        "contents_entries": toc_entries,
        "contents_depth": depth,
        "words_in_body_matter": matter_words["bodymatter"],
        "words_in_front_and_back_matter": matter_words["frontmatter"] + matter_words["backmatter"],
    }
    return audit


# --------------------------------------------------------------------------- content


def _block_text(block) -> str:
    if isinstance(block, Paragraph):
        return plain(block.text)
    if isinstance(block, LineBlock):
        return " ".join(plain(r) for r in block.rows)
    return ""


def indented_passages(content: BookContent, source: Source) -> list[tuple[int, int, str]]:
    """Runs of body paragraphs indented in the source (a hymn, a song, a letter, a quotation)
    that are printed as ordinary paragraphs: (first line, last line, section path)."""
    found = []
    for section in content.sections():
        if section.placement != "body":
            continue
        paragraphs = [b for b in section.blocks if isinstance(b, Paragraph)]
        indented = [p for p in paragraphs if len(p.lines) >= 2
                    and all(source.line(n).startswith("  ") for n in p.lines)]
        if not indented or len(indented) > INDENTED_SHARE * len(paragraphs):
            continue
        runs: list[list[int]] = []
        for paragraph in indented:
            if runs and paragraph.lines[0] - runs[-1][1] <= 2:
                runs[-1][1] = paragraph.lines[-1]
            else:
                runs.append([paragraph.lines[0], paragraph.lines[-1]])
        found += [(a, b, section.path) for a, b in runs]
    return found


def wrap_width(source: Source) -> int:
    """The width the plain text is wrapped at: the 90th percentile of its non-blank line lengths."""
    lengths = sorted(len(line.rstrip()) for line in source.lines if line.strip())
    return lengths[int(0.9 * (len(lengths) - 1))] if lengths else 0


def wrapped_like_prose(first: int, last: int, source: Source, width: int) -> bool:
    """True when the passage's lines (but each stanza's last) run to the wrap width: the line
    breaks are the transcriber's wrapping, so verse lines run together and `quote` is right."""
    inner = [len(source.line(n).rstrip()) for n in range(first, last)
             if source.line(n).strip() and source.line(n + 1).strip()]
    return bool(inner) and sum(n >= FULL_LINE * width for n in inner) * 2 >= len(inner)


def audit_content(content: BookContent, source: Source | None = None) -> Audit:
    """Faults in the cleaned book that book.yaml can fix, and hints for the reviewer."""
    audit = Audit()
    if source is not None:
        passages = indented_passages(content, source)
        width = wrap_width(source)
        for first, last, path in passages[:MAX_INDENTED_HINTS]:
            if wrapped_like_prose(first, last, source, width):
                kind = (f"its lines run to the wrap width ({width} characters), so its line breaks are the "
                        "plain text's wrapping, not the author's: use `quote`, which reflows each stanza "
                        "(`verse` would keep the false breaks)")
            else:
                kind = (f"its lines stop short of the wrap width ({width} characters), so its line breaks "
                        "look real: `verse` or `letter` keep them, `preformatted` also keeps the spacing")
            audit.hints.append(f"lines {first}-{last} are indented in the source but printed as ordinary "
                               f"paragraphs in {path}: verse, a song, a footnote, a letter, a cipher? A `blocks` "
                               f"entry sets it apart; {kind}")
        if len(passages) > MAX_INDENTED_HINTS:
            audit.hints.append(f"{len(passages) - MAX_INDENTED_HINTS} more indented passage(s) are printed as "
                               "ordinary paragraphs")
    chapter_words: list[tuple[int, str, int | None]] = []
    seen_transcriber = False
    for section in content.sections():
        text_words = 0
        for block in section.blocks:
            text = _block_text(block)
            text_words += words(text)
            line = block.lines[0] if getattr(block, "lines", None) else None
            stripped = text.strip()
            if GUTENBERG_TEXT.search(text) and section.placement == "body":
                audit.issues.append(GateIssue(
                    "leftover", f"Project Gutenberg text is left in {section.path}: “{stripped[:80]}”; "
                    "remove it with a removal or move body.start/body.end", line=line))
            elif isinstance(block, Paragraph) and HEADING_LEFT.match(stripped):
                audit.issues.append(GateIssue(
                    "leftover", f"“{stripped}” is printed as a paragraph in {section.path}: it looks like a "
                    "heading the structure missed", line=line))
            elif isinstance(block, Paragraph) and BARE_NUMERAL.match(stripped):
                audit.hints.append(f"line {line}: “{stripped}” stands alone in {section.path}; "
                                   "a missed heading, or a numbered section the book really has?")
            if TRANSCRIBER.search(text) and not seen_transcriber:
                seen_transcriber = True
                audit.hints.append(f"line {line}: a transcriber's note is kept in {section.path}; keep it only "
                                   "if it helps the reader (it is not part of the original book)")
        if section.level == "chapter":
            chapter_words.append((text_words, section.path, section.line))
    if len(chapter_words) >= 3:
        median = statistics.median(n for n, _, _ in chapter_words)
        for count, path, line in chapter_words:
            if count >= LONG_CHAPTER_MIN_WORDS and count > LONG_CHAPTER_FACTOR * median:
                audit.hints.append(f"line {line}: {path} has {count} words, {count / median:.0f}× the median "
                                   "chapter; a heading inside it may have been missed")
            elif count < SHORT_CHAPTER_WORDS:
                audit.hints.append(f"line {line}: {path} has only {count} words; is it a real chapter?")
        audit.stats = {"chapters": len(chapter_words), "median_chapter_words": int(median),
                       "shortest_chapter_words": min(n for n, _, _ in chapter_words),
                       "longest_chapter_words": max(n for n, _, _ in chapter_words)}
    return audit
