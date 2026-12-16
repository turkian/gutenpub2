"""Package pass of the best-practices audit: the EPUB files themselves (design D14).

Package metadata, navigation, landmarks, content documents and style sheets. What it finds
is a gutenpub fault, not a book.yaml one (code `package`): it is reported to the user and
never sent to the LLM. The content pass is in `gutenpub.audit`.
"""

from __future__ import annotations

import itertools
import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from gutenpub.audit import Audit, element_text, words
from gutenpub.issues import GateIssue, Severity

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


ACCESSIBILITY = (
    "schema:accessMode",
    "schema:accessModeSufficient",
    "schema:accessibilityFeature",
    "schema:accessibilityHazard",
    "schema:accessibilitySummary",
)


CSS_RULES = (
    (
        re.compile(r"position\s*:\s*fixed", re.IGNORECASE),
        "uses `position: fixed`, which reading systems ignore or break on",
    ),
    (
        re.compile(r"(?<![-\w])direction\s*:", re.IGNORECASE),
        "sets `direction`; writing direction belongs in the markup",
    ),
    (
        re.compile(r"font-size\s*:\s*[\d.]+(px|pt)\b", re.IGNORECASE),
        "sets an absolute font size; use em so the reader's size applies",
    ),
    (
        re.compile(r"!important", re.IGNORECASE),
        "uses `!important`, which overrides the reader's own settings",
    ),
)


@dataclass
class _ManifestItem:
    href: str  # resolved against the package document
    properties: frozenset[str]
    media_type: str | None


@dataclass
class _Contents:
    """What the navigation document's table of contents points at."""

    targets: list[str] = field(default_factory=list)
    entries: int = 0
    depth: int = 0


class _PackageAudit:
    """One pass over the EPUB files: each step records faults, in reading order of the package."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.issues: list[GateIssue] = []

    def fault(self, message: str, severity: Severity = "error") -> None:
        self.issues.append(GateIssue("package", message, severity))

    def xml(self, path: str) -> ET.Element | None:
        data = self.files.get(path)
        if data is None:
            self.fault(f"{path} is missing from the EPUB")
            return None
        try:
            # The EPUB is gutenpub's own output, built a moment ago: not untrusted XML.
            return ET.fromstring(data)  # noqa: S314
        except ET.ParseError as error:
            self.fault(f"{path} is not well-formed XML: {error}")
            return None

    def run(self) -> Audit:
        container = self.xml("META-INF/container.xml")
        rootfile = container.find(".//{*}rootfile") if container is not None else None
        opf_path = rootfile.get("full-path") if rootfile is not None else None
        opf = self.xml(opf_path) if opf_path else None
        if opf is None or opf_path is None:
            return Audit(issues=self.issues)
        metadata = opf.find(f"{{{OPF}}}metadata")
        metas = metadata.findall(f"{{{OPF}}}meta") if metadata is not None else []
        language = self.metadata(opf, metadata if metadata is not None else ET.Element("metadata"), metas)
        manifest = self.manifest(opf, opf_path, metas)
        spine = [
            manifest[idref].href
            for ref in opf.iterfind(f"{{{OPF}}}spine/{{{OPF}}}itemref")
            if (idref := ref.get("idref")) in manifest
        ]
        contents = self.navigation(manifest, spine)
        matter_words = dict.fromkeys(MATTER, 0)
        for href in spine:
            if href.endswith((".xhtml", ".html")):
                self.content_document(href, language, contents.targets, matter_words)
        self.stylesheets(manifest)
        return Audit(
            issues=self.issues,
            stats={
                "reading_order_pages": len(spine),
                "contents_entries": contents.entries,
                "contents_depth": contents.depth,
                "words_in_body_matter": matter_words["bodymatter"],
                "words_in_front_and_back_matter": matter_words["frontmatter"] + matter_words["backmatter"],
            },
        )

    def metadata(self, opf: ET.Element, metadata: ET.Element, metas: list[ET.Element]) -> str:
        """Check the package metadata; return the book's language ("" when missing)."""
        dc = {
            name: [e for e in metadata.findall(f"{{{DC}}}{name}") if (e.text or "").strip()]
            for name in ("identifier", "title", "language", "creator", "source")
        }
        properties = {m.get("property") for m in metas if m.get("property")}
        unique = opf.get("unique-identifier")
        if not any(e.get("id") == unique for e in dc["identifier"]):
            self.fault("the package has no dc:identifier matching its unique-identifier")
        for name in ("title", "language"):
            if not dc[name]:
                self.fault(f"the package has no dc:{name}")
        if "dcterms:modified" not in properties:
            self.fault("the package has no dcterms:modified date")
        if not dc["creator"]:
            self.fault("the package names no creator (dc:creator)", "warning")
        else:
            roles = {m.get("refines") for m in metas if m.get("property") == "role"}
            if not any(f"#{c.get('id')}" in roles for c in dc["creator"]):
                self.fault("dc:creator has no role refinement (marc:relators aut)", "warning")
        if not dc["source"]:
            self.fault("the package does not name its source (dc:source)", "warning")
        for name in ACCESSIBILITY:
            if name not in properties:
                self.fault(f"the accessibility metadata lacks {name}", "warning")
        return (dc["language"][0].text or "").strip() if dc["language"] else ""

    def manifest(self, opf: ET.Element, opf_path: str, metas: list[ET.Element]) -> dict[str, _ManifestItem]:
        """Manifest items by id; checks that the cover image is declared both ways."""
        manifest = {
            item.get("id", ""): _ManifestItem(
                _resolve(opf_path, item.get("href", "")),
                frozenset((item.get("properties") or "").split()),
                item.get("media-type"),
            )
            for item in opf.iterfind(f"{{{OPF}}}manifest/{{{OPF}}}item")
        }
        if not any("cover-image" in item.properties for item in manifest.values()):
            self.fault('no manifest item is marked as the cover image (properties="cover-image")')
        if not any(m.get("name") == "cover" for m in metas):
            self.fault('no <meta name="cover"> for EPUB 2 reading systems', "warning")
        return manifest

    def navigation(self, manifest: dict[str, _ManifestItem], spine: list[str]) -> _Contents:
        """A complete table of contents in reading order, and landmarks."""
        contents = _Contents()
        navs = [item.href for item in manifest.values() if "nav" in item.properties]
        if not navs:
            self.fault("the package has no navigation document")
            return contents
        nav = self.xml(navs[0])
        if nav is None:
            return contents
        by_type = {n.get(EPUB_TYPE): n for n in nav.iter(f"{{{XHTML}}}nav")}
        toc = by_type.get("toc")
        if toc is None or toc.find(f".//{{{XHTML}}}a") is None:
            self.fault("the navigation document has no table of contents")
        else:
            for ol in toc.findall(f"{{{XHTML}}}ol"):
                self._walk_contents(ol, 1, navs[0], contents)
            self._check_order(contents.targets, spine)
        marks = by_type.get("landmarks")
        found = {a.get(EPUB_TYPE) for a in marks.iter(f"{{{XHTML}}}a")} if marks is not None else set()
        for landmark in LANDMARKS:
            if landmark not in found:
                self.fault(f"the landmarks do not point at the {landmark}", "warning")
        return contents

    def _walk_contents(self, ol: ET.Element, level: int, nav_href: str, contents: _Contents) -> None:
        contents.depth = max(contents.depth, level)
        for li in ol.findall(f"{{{XHTML}}}li"):
            link = li.find(f"{{{XHTML}}}a")
            if link is not None:
                contents.entries += 1
                if not element_text(link):
                    self.fault("a contents entry has no label")
                contents.targets.append(_resolve(nav_href, link.get("href", "")))
            for sub in li.findall(f"{{{XHTML}}}ol"):
                self._walk_contents(sub, level + 1, nav_href, contents)

    def _check_order(self, targets: list[str], spine: list[str]) -> None:
        order = {href: index for index, href in enumerate(spine)}
        missing = [t for t in targets if t not in order]
        if missing:
            self.fault(f"contents entries point outside the reading order: {', '.join(missing[:3])}")
        positions = [order[t] for t in targets if t in order]
        if any(b < a for a, b in itertools.pairwise(positions)):
            self.fault("the table of contents does not follow the reading order")

    def content_document(
        self, href: str, language: str, toc_targets: list[str], matter_words: dict[str, int]
    ) -> None:
        """Language, title, matter, styles, image text and headings of one page."""
        doc = self.xml(href)
        if doc is None:
            return
        name = posixpath.basename(href)
        if not language or doc.get(XML_LANG) != language or doc.get("lang") != language:
            self.fault(f"{name} does not declare the book language in both xml:lang and lang")
        title = doc.find(f"{{{XHTML}}}head/{{{XHTML}}}title")
        if title is None or not element_text(title):
            self.fault(f"{name} has no <title>")
        body = doc.find(f"{{{XHTML}}}body")
        if body is None:
            self.fault(f"{name} has no body")
            return
        matter = body.get(EPUB_TYPE)
        if matter in MATTER:
            matter_words[matter] += words(element_text(body))
        else:
            self.fault(
                f"{name} does not say whether it is front, body or back matter (epub:type on <body>)",
                "warning",
            )
        if any(e.get("style") is not None for e in doc.iter()):
            self.fault(f"{name} has inline style attributes; styles belong in the style sheet")
        for img in doc.iter(f"{{{XHTML}}}img"):
            if img.get("alt") is None:
                self.fault(f"{name} has an image without alt text")
        for svg in doc.iter(f"{{{SVG}}}svg"):
            if svg.find(f"{{{SVG}}}title") is None and not svg.get("aria-label"):
                self.fault(f"{name} has an SVG image without a title or aria-label")
        self._headings(doc, name)
        has_heading = any(e.tag == f"{{{XHTML}}}h1" for e in body.iter())
        if has_heading and matter in ("bodymatter", "backmatter") and toc_targets and href not in toc_targets:
            self.fault(f"{name} has a heading but is not in the table of contents")

    def _headings(self, doc: ET.Element, name: str) -> None:
        """Heading levels never skip one, and one heading is never split over several elements."""
        previous = 0
        for element in doc.iter():
            level = HEADINGS.get(element.tag)
            if level is None:
                continue
            if previous and level > previous + 1:
                self.fault(f"{name} skips a heading level (h{previous} then h{level})")
            previous = level
        if any(
            a.tag in HEADINGS and b.tag in HEADINGS
            for parent in doc.iter()
            for a, b in itertools.pairwise(parent)
        ):
            self.fault(f"{name} splits one heading over several heading elements")

    def stylesheets(self, manifest: dict[str, _ManifestItem]) -> None:
        for item in manifest.values():
            if item.media_type != "text/css" or item.href not in self.files:
                continue
            css = self.files[item.href].decode("utf-8", "replace")
            for rule, why in CSS_RULES:
                if rule.search(css):
                    self.fault(f"{posixpath.basename(item.href)} {why}", "warning")


def _resolve(base: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href.split("#", maxsplit=1)[0]))


def audit_package(files: dict[str, bytes]) -> Audit:
    """Check the EPUB files (path -> bytes) against the best practices gutenpub follows."""
    return _PackageAudit(files).run()
