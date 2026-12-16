# Proposal

## Why

Project Gutenberg plain-text books are hard-wrapped, carry licence boilerplate, and only
suggest their structure through layout (capitals, roman numerals, blank lines), so the
ebooks made from them read poorly. Each book has its own quirks, so fixed rules alone fall
short, and hand-tuning every book takes too long. We want a repeatable pipeline that
turns a downloaded `.txt` into a clean, well-typeset EPUB 3 without changing the author's
text. It builds on the lessons in `docs/ebook-preparation-guide.md`.

## What Changes

- New CLI (`gutenpub`) with two main commands, wrapped in a Makefile:
  - `gutenpub init <book.txt>`: analyses the text and drafts `books/<slug>/book.yaml`.
    It runs an iterative loop: heuristic analysis, then an LLM plans the settings, the
    heuristics run, deterministic gates and an LLM review check the result, and the LLM
    patches `book.yaml`. The loop stops when no issues remain, when no progress is made,
    or after 5 iterations. It also searches for open-licence cover images and caches
    them. All network access happens here.
  - `gutenpub build <slug>`: offline and deterministic. It applies `book.yaml` to the
    source text and produces a browser preview (`build/<slug>/html/`) and an EPUB 3
    validated by epubcheck.
- `book.yaml`, a per-book configuration you can edit by hand, with a published schema. It
  is the only thing the LLM may change. Regexes may appear in it as data. The LLM never
  generates code.
- A tested library of cleanup rules: separate the Gutenberg header and licence from the body (the header becomes a
  Project Gutenberg credits page, the licence a back-matter page), rebuild
  paragraphs from hard-wrapped lines, convert `_italics_`, detect headings and structure,
  make deliberate removals (each with a reason), and apply typography profiles for each
  language.
- A tree structure model (`book > work > part > chapter`, each level optional). Version 1
  tunes heuristics for single works with chapters and optional parts.
- A generated cover from an open-licence image (Wikimedia Commons first, then a CC0
  museum source, then a text-only cover as a fallback), with a required credit on the
  rights and colophon pages.

Out of scope for this change: anthologies and magazines (the schema allows them, but
nothing is tuned for them), HTML or EPUB input, downloading from Gutenberg, an interactive
or web UI, and LLM-generated code.

## Capabilities

### New Capabilities
- `book-config`: the `book.yaml` schema, the tree structure model, how the config is
  validated (including regex safety), and how missing levels are filled in.
- `book-init`: the `init` command, made of heuristic analysis, the LLM plan, check and
  patch loop, its stopping rules and its iteration history.
- `book-cleanup`: turning source text into structured semantic blocks. It covers
  normalising versus removing, the visible-text check, removals with reasons, and the
  typography profiles (`en`, `fr`).
- `book-build`: the offline `build` command. It produces the HTML preview and the EPUB 3
  (spine, navigation, front and back matter, metadata, stylesheet) and validates it with
  epubcheck.
- `book-cover`: searching for, caching, choosing and composing the cover from an
  open-licence image, plus the credit requirements and the text-only fallback.

### Modified Capabilities
None. There are no existing specs.

## Impact

- New Python project (uv) in this repository: a CLI package, a rule library, tests, and a
  Makefile.
- Dependencies: PyYAML and a schema/validation library (e.g. Pydantic), `regex` (match
  timeouts), Pillow, an EPUB writer (ebooklib or a hand-written OPF), the Anthropic SDK
  (Claude, with the API key from the environment), an HTTP client for the cover search,
  pytest, and epubcheck (Java) for validation.
- External services, used only by `init`: the Anthropic API, Wikimedia Commons, and a CC0
  museum API.
- Repository layout: `books/<slug>/` (book.yaml, cache/, .init/ history) is committed.
  `build/` and `*.epub` are ignored.
