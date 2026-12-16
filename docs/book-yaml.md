# book.yaml

Every book lives in `books/<slug>/`, made of `book.txt` (the Gutenberg text, never edited),
`book.yaml` and `cache/`. `gutenpub init` drafts `book.yaml`. You review it, edit it if
needed, and run `gutenpub build <slug>`.

`book.yaml` is the only file the LLM may change during `init`. It is validated strictly.
Unknown keys are errors, and each problem is reported with its path (for example
`structure.chapters[3]`). Print the full JSON Schema with:

```sh
uv run gutenpub schema
```

## Header

`init` writes comment lines at the top of `book.yaml`. The first is the verdict (`Status:
READY`, `REVIEW NEEDED`, `NOT REVIEWED` or `NOT READY`; see `docs/llm-loop.md`). Then come the
run summary, and when they apply: **To review** (issues and hints left open), **Warnings Claude
dismissed** with their reason, **Review answers** to each hint and open question, and
**Claude's notes** from the plan and patch steps. `build` ignores the header; it is rewritten
the next time `init` runs.

## Line numbers

All line numbers refer to the **normalised** source: UTF-8 BOM removed, line endings
converted to LF, numbered from 1. They match what an editor shows for `book.txt`.
`source.sha256` binds the file to its source. If `book.txt` changes, every command
refuses to run until you run `gutenpub init --force` again.

## Example

```yaml
version: 1
source:
  file: book.txt
  sha256: 0d6b1f0c4a5e3f8e9b2c7d1a6e4f3b2c1d0e9f8a7b6c5d4e3f2a1b0c9d8e7f6a
meta:
  title: The Gods of Mars
  author: Edgar Rice Burroughs
  language: en                 # BCP 47 tag; picks the typography profile
  gutenberg_id: 64
  release_date: May 1, 1993
body:                          # the book, between the Gutenberg header and licence
  start: 23
  end: 9324
structure:
  front:
    - line: 58                 # "FOREWORD"
      kind: foreword
      title: Foreword
  chapters:                    # shorthand for one implicit (untitled) work
    - line: 187                # "CHAPTER I"
      heading_lines: 2         # + "THE PLANT MEN" on the next non-blank line
      label: Chapter I
      title: The Plant Men
    - line: 634
      heading_lines: 2
      label: Chapter II
      title: A Forest Battle
drop:                          # deliberate removals; each needs a reason
  - lines: [24, 57]
    reason: "[Illustration] marker, repeated title page and plain-text table of contents"
  - pattern: '^\s*\[Illustration\]\s*$'
    reason: "illustration marker without caption"
blocks:                        # verse | letter | preformatted | quote
  - lines: [4410, 4417]
    kind: verse
typography:
  profile: en                  # en | fr; default from meta.language
illustrations:
  captions: keep               # keep | drop
cover:
  mode: image                  # image | text
  file: cache/cover/01.jpg
  artwork_title: Gods of Mars-1918
  artist: Frank E. Schoonover
  licence: Public domain
  source_url: https://commons.wikimedia.org/wiki/File:Gods_of_Mars-1918.jpg
  layout: full                 # band (default) | full: the artwork already shows the title
  crop: [0.0, 0.0, 1.0, 1.0]   # optional: part of the image to keep, as fractions
```

## Sections

| Key | What it holds |
|---|---|
| `source` | Source file name (relative to the book folder) and the SHA-256 of its normalised text. |
| `meta` | `title`, `author`, `language` are required; `subtitle`, `gutenberg_id`, `release_date`, `illustrator` are optional. |
| `body` | `start` and `end`, the first and last lines of the book itself. Anything outside them (Gutenberg header, licence) is kept out of the text: `build` turns the header into the Project Gutenberg credits page after the cover, and the licence into a page at the end of the book. |
| `structure` | The heading tree, in reading order: `front`, then `works` (or the shorthand `parts` / `chapters`), then `back`. |
| `drop` | Deliberate removals, given either as `lines: [first, last]` or as `pattern` (optionally limited by `within: [first, last]`), each with a `reason`. |
| `blocks` | Line ranges set apart from the text. `verse` and `letter` keep their line breaks and indentation; `preformatted` keeps everything exactly (a cipher, a table: spacing, underscores, no typography changes); `quote` reflows each blank-separated group into a paragraph (verse or a footnote that the plain text wraps like prose). |
| `typography` | `profile`: `en` or `fr` (see `docs/typography.md`). |
| `illustrations` | `captions`: `keep` turns `[Illustration: …]` captions into caption blocks; `drop` removes them. |
| `cover` | `mode: text` for a typographic cover, or `mode: image` with `file` and the credit fields `artist`, `licence` and `source_url` (all required for an image cover). Optional `crop` and `layout`: see [Cover](#cover). |
| `rules` | The line rules `init` used for this book: the library's built-in rules as recorded, and any rule overridden or added for this book. Optional; see [Rules](#rules). |

### Structure tree

```
structure
  front[]      sections before the main text (kind: foreword, preface, ...)
  works[]      one per work; omitted for a single work (use parts/chapters)
    line, title, author                     (heading of the work)
    parts[]    optional
      chapters[]
    chapters[] when the work has no parts
  back[]       sections after the main text (epilogue, appendix, notes, ...)
```

Each node has:
- `line`: the line its heading starts on. It must not be blank.
- `heading_lines`: how many non-blank lines form the heading (default 1). These lines
  are replaced by the generated heading.
- `label` and `title`: what the generated heading shows, for example `Chapter I` and
  `The Plant Men`.

Nodes must be in strictly increasing line order. A node's text runs until the next
node's heading line.

A short story with no headings has an empty `structure`, and the whole body becomes one
untitled chapter.

### Patterns

`drop[].pattern` is a regular expression matched against each line (Python `regex`
syntax). To keep the build safe and readable:
- at most 200 characters;
- it must compile;
- it must finish within 50 ms on every line (this blocks catastrophic backtracking);
- it must match at least one line of the body. A pattern that matches nothing is
  reported as unused.

### Rules

`init` finds headings with **line rules**: named regular expressions matched against whole
lines. The library has built-in rules (`heading.chapter_word`, `heading.part_word`,
`heading.roman_alone`, `heading.number_alone`). When a book writes its headings in a form they
do not know, `init` (Claude, or you) can change the rule set in `book.yaml`:

```yaml
rules:
  version: 1                    # the library's rules version when these rules were recorded
  items:
    - id: heading.number_alone
      kind: heading
      origin: override          # replaces the built-in rule with the same id
      pattern: '^\s*_?(?P<num>\d{1,3})\.\s+(?P<title>.+?)_?\s*$'
      reason: centred italic headings such as '_2. The Tale of Inspector Legrasse._'
      matches: 3
    - id: drop.page_number
      kind: drop
      origin: added             # a new rule, for this book only
      pattern: '^\s*\[Pg \d+\]\s*$'
      reason: scanned page numbers
      matches: 41
    - id: heading.roman_alone
      kind: heading
      origin: builtin           # recorded as init used it
      pattern: '^\s*(?P<num>[IVXLCDM]+)\.?\s*$'
      matches: 0
```

Each rule has:
- `id`: `<kind>.<name>`. An `override` uses the id of a library rule; an `added` rule uses a
  new id.
- `kind`: `heading` (captures the number as `(?P<num>...)`, and may capture `title` and
  `word`, e.g. "Chapter"), `drop` (each run of matching lines is removed, with the rule's
  `reason`) or `block` (each run of matching lines becomes a block of the kind given in
  `block`). Heading rules may set `level: part`; the default is `chapter`.
- `origin`: `builtin`, `override` or `added`. `reason` is required unless `builtin`.
- `matches`: how many lines of the body it matched, written by `init`.

Rules only **select lines**: they never change the text. They run in `init` only. `init`
writes their matches into `structure`, `drop` and `blocks` as ordinary line numbers, and each
entry names its rule in a `rule` field (`- line: 340` / `rule: heading.number_alone`). `build`
reads the line numbers and never runs a rule, so editing a pattern changes nothing until the
next `init`. An entry without `rule` was written by hand or by Claude, and `init` keeps it when
the rules change. An entry with `rule` is rewritten from that rule's matches, keeping its label
and title if its line is unchanged.

A heading rule must follow a blank line (or the start of the body), as the built-in
`roman_alone` and `number_alone` rules do; an override of `chapter_word` or `part_word` keeps
their looser check. Rule patterns are checked like `drop[].pattern` (see [Patterns](#patterns)),
except that a `builtin` rule may match nothing and may be longer than 200 characters.

**Re-running `init`.** When `book.yaml` already has `rules`, `init --force` uses the recorded
rules, not the library's current ones, so a newer gutenpub does not silently change the book.
A library rule missing from `items` is used as it is. If the recorded `version` is older than the
library's, `init` says so. `init --force --refresh-rules` takes the library's current built-in
rules, keeps the overrides and added rules, and records the new version.

### Cover

`init` searches Wikimedia Commons (when `GUTENPUB_CONTACT` is set: Wikimedia asks automated
clients for a contact), then the Met's Open Access collection, and keeps up to 5
open-licence candidates in `books/<slug>/cache/cover/` (`01.jpg`, `02.jpg`…) with their credits
in `credits.yaml`. With Claude available, it looks at the candidates and fills in `cover`;
otherwise it takes the best-ranked one.

- `crop: [left, top, right, bottom]`: fractions of the width and height to keep, from 0 to 1.
  Used for scans of whole book pages, to keep only the illustration. Leave it out to keep the
  whole image.
- `layout: band` puts the image above a dark band with the title and author. `layout: full`
  shows the image alone, for cover art that already carries the title.
- The composed cover is 1600×2560. A small image is enlarged at most 2.5 times; any space
  left is filled with a blurred copy of the same image.

**To switch to another candidate**, open `cache/cover/credits.yaml`, pick an entry, and copy
its `file`, `title` (as `artwork_title`), `artist`, `licence` and `source_url` into `cover`.
Adjust or remove `crop` and `layout` for the new picture, then run `gutenpub build <slug>`.

**To use your own image**, put it in the book folder and fill in the same fields. `build`
refuses an image cover without `artist`, `licence` and `source_url`. **For a text-only
cover**, set `mode: text`.

