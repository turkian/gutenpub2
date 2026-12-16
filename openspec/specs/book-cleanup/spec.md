# book-cleanup Specification

## Purpose

Turns the Gutenberg source text into structured semantic blocks (headings, paragraphs,
verse, breaks, illustrations) without losing or altering the author's text, except for
deliberate removals that are recorded with a reason.

## Requirements

### Requirement: Source is never modified
Cleanup SHALL read `book.txt` and SHALL NOT write to it.

#### Scenario: Build leaves source intact
- **WHEN** a build completes
- **THEN** `book.txt` is byte-identical to before the build

### Requirement: Input normalisation
Cleanup SHALL remove a UTF-8 BOM and convert CRLF and CR line endings to LF before line
numbering.

#### Scenario: BOM and CRLF
- **WHEN** the source starts with a BOM and uses CRLF endings
- **THEN** line 1 starts with the header text and no line ends with a carriage return

### Requirement: Gutenberg boilerplate removal
Cleanup SHALL keep everything outside the body bounds given in `book.yaml` (header and
licence) out of the book's text and SHALL list it in the build report. The header and the
licence are shown on their own pages instead (see book-build).

#### Scenario: Licence kept out of the text
- **WHEN** the body ends at the `*** END OF` marker
- **THEN** no text from the Project Gutenberg licence appears in a front, body or back section
  built from the structure; it appears only on the licence page

### Requirement: Paragraph reconstruction
Cleanup SHALL join hard-wrapped lines into paragraphs, splitting on blank lines, and SHALL
collapse runs of inner spaces into one space.

#### Scenario: Hard-wrapped paragraph
- **WHEN** a paragraph spans 4 lines of about 70 columns, followed by a blank line
- **THEN** the output has one paragraph containing the 4 lines joined with single spaces

### Requirement: Line-preserving blocks
Blocks marked in `book.yaml` as verse, letters or other line-preserving types SHALL keep
their line breaks and leading indentation.

#### Scenario: Poem kept
- **WHEN** lines 200–212 are marked as verse
- **THEN** each of those lines is a separate line in the output, with its indentation kept

#### Scenario: Cipher kept exactly
- **WHEN** a runic cryptogram is marked as `preformatted`
- **THEN** its spacing and every character, underscores included, are kept as in the source, with no emphasis or typography changes

### Requirement: Quote blocks
Blocks marked as `quote` SHALL be set apart from the text, with each blank-separated group of
lines reflowed into one paragraph, for verse or a footnote that the plain text wraps like prose.

#### Scenario: Hymn wrapped like prose
- **WHEN** the hymn at lines 2280-2296, wrapped like prose in the source, is marked as `quote`
- **THEN** it is rendered as a set-apart quotation with one paragraph per stanza, and no text is lost

### Requirement: Inline emphasis
Text wrapped in underscores (`_text_`) SHALL become emphasis, including when it spans
wrapped lines. Underscores that do not form a pair SHALL be kept as they are.

#### Scenario: Italic across lines
- **WHEN** `_Traité de Cristallographie` ends one line and `transcendante_,` starts the next
- **THEN** the output contains the whole title as one emphasised span followed by a comma

### Requirement: Visible-text check
After normalising, cleanup SHALL compare the text with whitespace and emphasis markers
removed against the source body minus recorded removals, and SHALL report every
difference with its chapter and line.

#### Scenario: Normalising preserved text
- **WHEN** paragraph rebuilding and emphasis conversion run on a chapter
- **THEN** the visible-text check reports no difference

#### Scenario: Lost text detected
- **WHEN** a rule drops a line that is not covered by a recorded removal
- **THEN** the check reports a difference, naming the chapter and the line

### Requirement: Recorded removals
Each removal (the plain-text table of contents, transcriber notes, illustration
placeholders, and so on) SHALL come from `book.yaml` and SHALL appear in the build
report with its lines and reason.

#### Scenario: Plain-text TOC dropped
- **WHEN** `book.yaml` removes lines 34–57 with reason "plain-text table of contents"
- **THEN** those lines are absent from the output and listed in the build report with that reason

### Requirement: Illustration placeholders
`[Illustration]` and `[Illustration: caption]` markers SHALL be removed, or turned into
captions when `book.yaml` says to keep captions, and SHALL never be left as raw bracketed
text.

#### Scenario: Caption kept
- **WHEN** captions are kept and the text contains `[Illustration: The cold, hollow eye of a revolver]`
- **THEN** the output contains a caption block with that text and no brackets

### Requirement: Typography profiles
Cleanup SHALL apply the typography profile set by the book language. The `en` and `fr`
profiles SHALL be available, and changes that alter characters SHALL be listed in the
profile and applied after the visible-text check.

#### Scenario: French punctuation spacing
- **WHEN** the profile is `fr` and the text is `«Bon, me dis-je` and `Lidenbrock!  s'écria`
- **THEN** the output has a non-breaking space inside the guillemets and a narrow non-breaking space before `!`, with no double spaces

#### Scenario: English quotes
- **WHEN** the profile is `en` and the text contains straight double quotes around dialogue
- **THEN** the output uses curly opening and closing quotes

### Requirement: Heading detection rules
Cleanup SHALL turn the structure nodes in `book.yaml` into headings, using the node's
label and title, and SHALL remove the source heading lines from the chapter text.

#### Scenario: Roman numeral heading
- **WHEN** a chapter node points to line 58, which contains only `I`
- **THEN** the chapter starts with a heading for `I` and line 58 does not appear as a paragraph
