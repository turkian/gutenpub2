# Spec Delta

## Purpose

Produces, offline and deterministically, a browser preview and a valid EPUB 3 from a
book's source text, its `book.yaml` and its cached assets.

## ADDED Requirements

### Requirement: Offline build
`build` SHALL NOT make any network request and SHALL NOT call an LLM.

#### Scenario: No network
- **WHEN** `build` runs with networking disabled
- **THEN** it completes successfully for a book whose `init` has finished

### Requirement: Deterministic output
Two builds from the same source, `book.yaml` and cache SHALL produce identical preview
HTML files and EPUB content documents. Only the build date is allowed to differ.

#### Scenario: Rebuild
- **WHEN** `build` runs twice without changes
- **THEN** the preview HTML files are byte-identical

### Requirement: Browser preview
`build` SHALL write an HTML preview under `build/<slug>/html/` with an index page and
previous/next navigation, and that navigation SHALL NOT appear in the EPUB.

#### Scenario: Preview navigation
- **WHEN** the user opens `build/<slug>/html/index.html`
- **THEN** they can go through every page in reading order using previous/next links

### Requirement: Reading order and front/back matter
The EPUB spine SHALL be, in order: the cover, the Project Gutenberg page, the title page,
the rights page, a short contents page, the front matter, the body (part divider pages only
for explicit parts, then chapters), the back matter, the Project Gutenberg licence, and the
colophon. The Project Gutenberg pages are left out for a source that does not come from
Project Gutenberg.

#### Scenario: Novel without parts
- **WHEN** the book has an implicit work and no parts
- **THEN** the spine contains no part divider page

### Requirement: Navigation follows the tree
The EPUB navigation document SHALL nest entries as the structure tree does, in reading
order, and SHALL omit implicit levels.

#### Scenario: Parts in menu
- **WHEN** the book has 2 parts of 10 chapters each
- **THEN** the reader menu shows 2 entries, each with 10 nested chapters

### Requirement: Project Gutenberg credits page
When the source's header names Project Gutenberg, the page after the cover SHALL credit it,
typeset from the header: title, author, release date, eBook number with its link, and the
header's `Credits:` (the volunteers who produced the text). It SHALL show the licence
sentence of paragraph 1.E.1 word for word, as the source gives it, linked to the licence
page, or to https://www.gutenberg.org/license when the source has no licence.

#### Scenario: Volunteers credited
- **WHEN** the header says `Credits: Greg Weeks, David Wilson and the Online Distributed Proofreading Team`
- **THEN** page 2 of the EPUB names them, with the eBook number and the 1.E.1 sentence

### Requirement: Project Gutenberg licence page
The source text after the body (from the `*** END OF` marker to the end of the file) SHALL
be a back-matter page listed in the contents. Its paragraphs are reflowed, its wording is
kept exactly, and no typography profile is applied to it.

#### Scenario: Full licence included
- **WHEN** the source ends with the full Project Gutenberg licence
- **THEN** the licence page contains "THE FULL PROJECT GUTENBERG LICENSE" and every
  numbered section of it, and the contents link to it

### Requirement: Rights and colophon content
The rights page SHALL state that the text is in the public domain from Project Gutenberg
(with the ebook number when known) and SHALL credit the cover image. It SHALL NOT say that
the Project Gutenberg header or licence was removed. The colophon SHALL
describe how the edition was made, the typography profile, and the number of recorded
removals.

#### Scenario: Cover credit shown
- **WHEN** the cover uses an image credited "Édouard Riou, public domain, via Wikimedia Commons"
- **THEN** that credit appears on the rights page and in the colophon

### Requirement: Metadata
The EPUB SHALL include a stable identifier derived from the book, plus title, creator,
language, source, rights and the cover image declaration. The creator SHALL be refined with
its MARC relator role and, for a personal name, a sort name (`file-as`); an illustrator in
`meta` SHALL be a contributor with role `ill`. Every content document SHALL say on `<body>`
whether it is front, body or back matter.

#### Scenario: Stable identifier
- **WHEN** the same book is built twice
- **THEN** both EPUBs have the same identifier

### Requirement: Reader-friendly stylesheet
The EPUB stylesheet SHALL NOT set a font family on the body, SHALL use relative units,
and SHALL keep headings with the text that follows them.

#### Scenario: Reader font respected
- **WHEN** the user changes the font on an e-reader
- **THEN** body text uses the font the user chose

### Requirement: Validation gate
`build` SHALL run epubcheck on the generated EPUB and SHALL exit with an error status
when it reports any error.

#### Scenario: epubcheck error fails the build
- **WHEN** epubcheck reports 1 error
- **THEN** `build` prints the error and exits with a non-zero status

#### Scenario: Contents out of order fail the build
- **WHEN** a chapter list in `book.yaml` repeats a label or its numbering goes back
- **THEN** `build` writes the EPUB, reports the contents check error and exits with status 3 (not ready)

#### Scenario: Best-practices audit fails the build
- **WHEN** the audit of the written EPUB reports an error, such as a page without the book language or a table of contents out of reading order
- **THEN** `build` reports it and exits with status 3 (not ready); audit warnings and hints are reported without failing

### Requirement: Build report
`build` SHALL print a report listing the best-practices audit (errors, warnings, hints),
visible-text check warnings, recorded removals, validation results and the output file size.

#### Scenario: Clean build
- **WHEN** a build has no warnings
- **THEN** the report shows 0 visible-text warnings, 0 epubcheck errors and the EPUB size

### Requirement: Book typography
The stylesheet SHALL lay text out for comfortable reading: indented paragraphs separated by
a small gap, no indent after a heading, scene break or caption, justified and hyphenated text
with 1.5 line spacing set on `body` only (so the reader's own settings override it), and serif
headings that inherit the reader's font. Chapter pages SHALL open with a sink, a
small-caps label, a rule and the title, and the first words of the chapter SHALL be set in
small caps.

#### Scenario: Chapter opening
- **WHEN** a chapter page is rendered
- **THEN** its first paragraph has no indent and starts with a small-caps lead-in

### Requirement: Accessibility metadata
The package SHALL declare schema.org accessibility metadata (accessMode,
accessModeSufficient, accessibilityFeature, accessibilityHazard, accessibilitySummary), and
the cover image SHALL have a text alternative.

#### Scenario: Metadata present
- **WHEN** a book is built
- **THEN** content.opf contains the accessibility properties and EPUBCheck reports no errors
