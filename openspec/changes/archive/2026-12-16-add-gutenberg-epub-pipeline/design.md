# Design

## Context

The repository is empty apart from `docs/ebook-preparation-guide.md`, the lessons from
the Strobist blog-to-EPUB pipeline. Its principles apply here as they stand: never edit
the source, keep normalising separate from removing, account for everything, and
validate on every build. Motivation and scope are in proposal.md.

Gutenberg `.txt` input observed in the samples (`../gutenpub/books/`):
- Optional UTF-8 BOM, CRLF line endings, lines hard-wrapped at about 70 columns, and a
  blank line between paragraphs.
- A header (`Title:`, `Author:`, `Release date: … [eBook #N]`, `Language:`), the body
  between `*** START OF …` and `*** END OF …`, and a long licence after it.
- The structure is only implied by layout: `CHAPTER I. Title`, a roman numeral alone on a
  line (`I`), a plain-text table of contents that repeats the headings, and
  `[Illustration: …]` placeholders.
- `_italics_` written with underscores, and French dialogue with `«  »`, `—` and double
  spaces before `!` and `?`.

## Goals / Non-Goals

**Goals:**
- `build` is pure: the same `book.txt` + `book.yaml` + cache produce a byte-identical EPUB,
  except for its build date.
- The LLM is an optional advisor inside `init`. `build` never calls it, and `init`
  without an API key still writes a usable heuristic-only `book.yaml`.
- Every decision that affects the book can be read and edited in `book.yaml`.

**Non-Goals:**
- Getting the structure right with heuristics alone on hard books. The loop and your
  review cover the rest.
- Running in parallel, or processing many books in one batch (one book per command).

## Decisions

### D1. Two commands and one config file, the network used only in `init`
`init` = analyse + loop + cover search, and it writes `books/<slug>/`. `build` = offline
and deterministic. This follows the guide's "download once, build offline" rule.
*Alternative:* one command that does everything. Rejected: builds would not be
repeatable, the LLM would be called on every build, and there would be nowhere for you
to review the result.

### D2. The LLM edits `book.yaml` only, with regexes as data (option "A+")
Cleanup behaviour lives in a tested Python rule library. The LLM picks rules and sets
their parameters, lists line ranges for structure and removals, and may supply regex
patterns as strings. It never writes code.
*Alternatives:* (A) config without regexes, too rigid for odd headings; (B) LLM-written
cleanup code, which can't be reproduced or tested, and running generated code is risky.
When the loop keeps failing on a kind of book, you add a new rule to the library, with
its keep and drop tests.
*Extended by change `add-book-rules`:* the line patterns became named rules that a book can
override or extend in `book.yaml`, and the LLM can look up lines it has not seen (probes, line
spans), so a book with an unknown heading form no longer needs a library change first.

### D3. Treat `book.yaml` as untrusted input, checked against a schema
A typed model (Pydantic) defines the schema and exports it as JSON Schema, which is the
contract handed to the LLM. Every LLM patch is parsed and validated. A failure becomes
one more issue fed back to the loop, never a crash. Regex safety: a maximum pattern
length, compilation with the `regex` module and a match timeout, and every pattern must
match at least one line of the body.

### D4. Tree structure with implicit levels
`book > works[] > parts[] > chapters[]`, plus `front[]` and `back[]`. Any level can be
left out. The loader fills in one unnamed work, and no parts when none are given. An
implicit level produces no divider page and no menu entry. The EPUB nav is built from
the tree in reading order, which satisfies epubcheck NAV-011 by construction.
*Alternative:* a flat chapter list now, made into a tree later. Rejected: every saved
`book.yaml` would need migrating.

### D5. Structure is anchored to line numbers in the source text
Every node and removal points to **line numbers in the normalised source** (BOM removed,
LF endings). This is the "line space". Heuristics produce candidates in line space, the
LLM answers in line space, and `build` slices the text in line space. `book.yaml` stores
a hash of the source so that a changed `book.txt` is detected and refused.
*Alternative:* anchors based on the text content. More robust to edits, but the source
never changes (rule 1), so line numbers are simpler and exact.

### D6. Processing order in `build`
```
read + hash check -> body bounds -> removals (with reasons) -> structure split
  -> per chapter: unwrap paragraphs -> inline markup (_x_ -> <i>) -> special blocks
     (verse/letters: keep lines) -> typography profile -> blocks
  -> visible-text check (normalising steps only) -> HTML -> EPUB -> epubcheck
```
The visible-text check compares the text with **all whitespace removed and markup
markers removed** (`_` used for italics) before and after normalising. Unwrapping lines
and adding typographic spaces leave it unchanged. Typographic replacements that do change
characters (straight quotes to curly quotes, `--` to an em dash) are applied
**after** the check and are listed in the typography profile.

### D7. The `init` loop
```
analyse (no LLM): header facts, line-length stats, heading candidates, TOC block,
                  quote style, italics count, illustration markers, odd blocks
plan    (LLM):    facts + head/tail excerpts + candidates -> book.yaml v1
loop i=1..5:
  run heuristics with book.yaml vi
  gates (no LLM; all must pass): schema valid, visible-text check, chapters in order and
         matching the detected TOC, paragraph-length outliers under threshold,
         epubcheck 0 errors
  review (LLM): targeted excerpts only (each chapter start, removed blocks, longest and
                shortest paragraphs, borderline candidates) -> issues[]
  stop if no gate failures and no issues | same issues twice | i == 5
  patch  (LLM): issues -> new book.yaml v(i+1) (whole file, re-validated)
```
Each iteration writes `books/<slug>/.init/iter-NN/` (book.yaml, gate report, issues, LLM
token usage). The final `book.yaml` is copied to `books/<slug>/book.yaml` with a header
comment summarising the run and any remaining issues.
*Why excerpts and not the whole book:* a 10k-line novel is about 100k tokens per call.
The heuristics already know where the risk lies.

### D8. LLM integration
Anthropic SDK, with the key from `ANTHROPIC_API_KEY`. The model is set by the
`GUTENPUB_MODEL` environment variable or a CLI flag. The default is the latest capable
Claude model, chosen when this is implemented. Structured output: the LLM returns the
whole `book.yaml` as YAML, which is then validated (D3). Prompts live as versioned files
in the package, so changes to them show up in the history. Without an API key, `init`
stops after `analyse` and writes the heuristic draft, with a warning.

### D9. Cover
`init` searches Wikimedia Commons (title, author, and illustrator if one is detected)
and then a CC0 museum API. Only files with a licence it can read and accept (public
domain, CC0, CC BY, CC BY-SA) are kept. It caches 3 to 5 candidates in `cache/cover/`
with a `credits.yaml` (author, title, licence, source URL), and the LLM picks one
(without an LLM, the first). `build` composes a 1600×2560 cover with Pillow, as in the
guide: it trims borders, puts the image in the top ~64% and the title in a band
underneath, and uses a full-page SVG cover page with its own CSS. With no candidate, or
with `cover: text-only`, it makes a typographic cover. The exact APIs are confirmed by a
spike before the cover code is written.

### D11. Cover sources and choice (spike results, 2026-12-15)
- **Wikimedia Commons**: `w/api.php?action=query&generator=search&gsrnamespace=6` with
  `prop=imageinfo&iiprop=url|size|mime|extmetadata&iiurlwidth=1600`. The licence comes from
  `extmetadata.License` (`pd`, `cc0`, `cc-by-*`, `cc-by-sa-*`), the artist from `Artist`
  (HTML, stripped). `iiurlwidth` gives a cover-sized download. Search answers
  `cirrussearch-too-busy-error` under load: retry with back-off. Results mix in other books,
  PDF/DjVu scans and thumbnails, so files are filtered (JPEG/PNG, short side ≥ 600 px, title
  words in the file name or object name).
- **Museum: the Met** (Open Access, CC0). `public/collection/v1.1/search?q=…&hasImages=true`
  returns object IDs (the v1 search was retired on 2026-10-01); `v1/objects/{id}` gives
  `isPublicDomain` (the search filter is ignored, so it is checked per object), `primaryImage`,
  `artistDisplayName`, `objectURL`. The Art Institute of Chicago was rejected: its search API
  works, but its IIIF image server answers automated clients with a Cloudflare challenge.
  Rijksmuseum needs an API key.
- **Politeness**: one request per second, up to 3 retries with back-off on 429/5xx/too-busy.
  Wikimedia's robot policy answers 403 to clients without a contact in the User-Agent, so the
  User-Agent is `gutenpub/<version> (<contact>; ebook cover search) python-httpx/<version>` with
  the contact taken from `GUTENPUB_CONTACT`. It is never guessed: without it, Commons is skipped
  and the user is told how to enable it. No browser or curl User-Agent is faked.
- **Without an LLM**, Met results (keyword matches, not checked visually) are not used; only
  Commons files whose names match the book are.
- **Choice**: scans of whole book pages are common (Verne's 1867 Riou edition), and some
  artworks already show the title (Schoonover's 1918 Gods of Mars cover). The LLM therefore
  looks at small thumbnails of the candidates and returns the pick, an optional crop box (as
  fractions) around the illustration, and whether the image already carries the title. Without
  an LLM, the best-ranked candidate is used uncropped. `book.yaml` stores `cover.crop` and
  `cover.layout` (`band`: image above a title band; `full`: the image alone, for artworks that
  show the title).

### D12. Reading design
Book typography rather than web layout: indented paragraphs with a small gap between them
(0.6em, chosen after reading on a real reader: without it, paragraphs ran together), no indent
after a heading, break or caption, justified text with hyphenation and 1.5 line spacing.
These defaults sit on `body` only, so reader settings override them. Serif headings inherit the
reader's font. Chapter pages open lower on the page with a small-caps label, a thin rule and
the title, and the first words of the chapter in small caps (a robust alternative to drop
caps, which e-readers render unevenly). Scene breaks are centred asterisms. Title, part and
work pages are centred. No colours or fonts are forced, so night modes and reader fonts work.
The package carries schema.org accessibility metadata (access modes, features, hazards,
summary), and the cover image has a text alternative.

### D13. One command
`gutenpub make <file.txt>` runs `init` (heuristics, LLM loop, cover search and choice) and then
`build` with EPUBCheck, and prints where the EPUB is. If `books/<slug>/book.yaml` exists, it is
kept (hand edits win) and only the build runs, unless `--force` is given. `make book SRC=…` in
the Makefile calls it.

Every run ends with a verdict, because a run that "finished" is not a book that is ready: READY,
REVIEW NEEDED, NOT REVIEWED or NOT READY, printed last and written as the first header line of
`book.yaml`. The contents must read in order: a deterministic `toc_numbering` gate (labels repeated
or numbers going back within one list) is an error, so the loop patches instead of reviewing, and
`build` refuses such a book (exit 3). The review is also shown the contents outline and asked to
check it. Found on the Astounding anthology, where five stories' chapters had been flattened.

### D14. Best-practices audit
The review checks that the book is complete, well made and follows "EPUB 3 Best Practices"
(Garrish & Gylling) as far as a Gutenberg text allows. Two deterministic passes run in every
loop iteration and in `build` (`audit.py`):

- the package audit reads the EPUB as rendered from the current `book.yaml`: required metadata
  (identifier, title, language, `dcterms:modified`), creator role and sort name, source,
  cover image, accessibility metadata, a navigation document whose contents cover every page
  with a heading in reading order, landmarks (cover, toc, bodymatter), `epub:type` front/body/
  back matter on `<body>`, `xml:lang` and `lang` on every page, no `style` attributes, alt text,
  no skipped or split headings, and CSS without `position: fixed`, `direction`, absolute font
  sizes or `!important`. Its findings are gutenpub bugs (code `package`): reported, written to
  the `book.yaml` notes, never sent to the LLM; an error makes the verdict NOT READY;
- the content audit reads the cleaned book. Sure faults (Project Gutenberg text left in the
  body, "CHAPTER XII" printed as a paragraph) are issues with a source line, patched like any
  other, so the loop adjusts `book.yaml`, rebuilds and evaluates again. Suspicions that would
  make the loop chase false positives (a chapter 4× the median, one under 150 words, a bare
  numeral, a transcriber's note) are hints given to the review with the book's numbers
  (pages, words, contents entries); the review confirms them from the excerpts or drops them.

Out of scope for a plain-text source: an NCX (EPUB 2 readers get `meta name="cover"` only),
footnote markup, page lists and image figures beyond the cover. First run: all five sample books
passed with 0 errors; the audit's transcriber-note hint found the plain-text file notes kept at
the end of *Astounding*, now excluded by `body.end`.

### D15. Lessons from the Moby-Dick run
The first Moby-Dick run (3 iterations, about $1) ended REVIEW NEEDED on a false warning, and
showed four gaps, all fixed:

- the contents detector split the plain-text contents list where an entry wraps onto a second
  line ("…Then Have a Talk / over Him."), so it saw 62 of 135 entries, and the draft made 73
  false chapters out of the rest. An entry may now wrap onto two lines; a list that starts in
  the opening is dropped whole, past the 150-line window;
- Claude rightly called the resulting `toc_mismatch` warning false, but the loop could only stop
  with "no progress" one call later. The patch step may now dismiss a deterministic warning with
  a reason; the reason is kept in `book.yaml` and the verdict. Errors, review findings and
  package faults cannot be dismissed, so a dismissal never hides a broken book;
- the `book.yaml` header listed the heuristic draft's notes ("105 chapters left out of the
  parts") after Claude had fixed them. They are now listed only when no LLM reviewed the book;
- the plan's open question ("the hymn in Chapter 9 may deserve a verse block") was saved only in
  the iteration history, and the hymn stayed printed as prose. Every step's notes now go to
  every later review, with excerpts of the lines they cite, and the audit hints at indented
  passages printed as paragraphs (it also found Verne's runic cryptogram and inline footnotes).

The redraft (2 iterations, about $0.65) converged READY with no false chapters, but left the
hymn as prose: the review saw the hint, the lines and the open question, and said nothing. No
block kind fitted (`verse` would keep the plain text's prose-like breaks), and nothing made the
review account for a hint. So the `quote` block kind sets a passage apart and reflows each
stanza, and the review answers every hint and open question (`accepted` with a reason, or an
issue); a hint left unanswered makes the verdict REVIEW NEEDED. `preformatted` blocks are now
kept exactly (spacing, underscores, no typography), which fixed Verne's cryptogram columns.

A third redraft (3 iterations, about $1) converged READY on its own: the review answered all six
hints and every open question, and the patch added the four blocks. One round was spent on
the kind: the second review asked for `verse` on the songs, and the patch kept `quote`, quoting
mid-phrase breaks ("deepening down / to doom"). The shared system prompt still described
`blocks` as keeping line breaks and did not name `quote`. Now the indented-passage hint
measures the passage against the text's wrap width (90th percentile of line lengths): lines
that run to it mean the plain text wrapped the verse like prose, and the hint says `quote`;
shorter lines mean real breaks, and it says `verse` or `letter`. The system, review and patch
prompts give the same test. Each round's `usage.json` now also counts the plan or patch call
that wrote its `book.yaml`, so the rounds add up to the run's total. The next redraft chose
`quote` in the first review and converged READY in 2 iterations (4 calls, about a third fewer
tokens). It answered the 45-word Chapter 122 hint `issue` while calling it "not a fault"; the
review prompt now says `issue` only for a problem it also lists in `issues`.

### D16. Crediting Project Gutenberg
The Gutenberg header and licence used to be dropped, with a one-line credit on the rights
page. They are now kept, for two reasons: the volunteers who transcribed and proofread the
text deserve the credit, and the licence asks for it. Paragraph 1.E.1 requires its licence
sentence, with access to the full licence, wherever the Project Gutenberg name is associated
with a copy (1.E.4: do not remove the full licence), and our books carry that name.

- Page 2, right after the cover: a typeset credits page built from the header (title,
  author, release date, eBook number and link, `Credits:`), with the 1.E.1 sentence word for
  word as the source gives it, linked to the licence page. A typeset page rather than the
  header verbatim: it reads like the rest of the book.
- The licence: a back-matter page before the colophon, in the contents. Paragraphs are
  reflowed but the text is not touched, and no typography profile is applied: it is a legal
  text.
- Both pages are read by `build` from `book.txt` (the lines outside `body`), so `book.yaml`
  gains nothing and earlier configs build unchanged. The text check and the content audit
  see only the structure, so licence wording cannot be flagged as leftover text.
- The colophon lists the header and licence as moved to their own pages, not removed. The
  rights page no longer says they were removed.

### D17. No browser preview
`build` used to write the book a second time as HTML pages (`build/<slug>/html/`, with
previous/next links and its own stylesheet) for checking in a browser. It was not used:
books are read and checked as EPUBs. `build` now writes only the EPUB, and the
determinism check compares two EPUBs built with the same date, which is a stronger test
than comparing the preview files.

### D10. Stack and layout
Python with uv; `typer` for the CLI; Pydantic; `regex`; PyYAML (`ruamel.yaml` if keeping
comments turns out to matter); Pillow; ebooklib, with every page declared as
`application/xhtml+xml` (guide, OPF-043); `httpx`; pytest; epubcheck through `make check`.
```
src/gutenpub/{cli, config, analyse, rules/, typography/, structure, html, epub, cover, llm/}
books/<slug>/{book.txt, book.yaml, cache/, .init/}   committed
build/<slug>/{html/, <slug>.epub}                    ignored
tests/ (fixtures cut from the sample books)
```

## Risks / Trade-offs

- [The LLM loop does not settle, for example by flipping a chapter in and out] → a
  "same issues twice" stop, a maximum of 5 iterations, and the full history kept in
  `.init/` so you can see what happened.
- [The LLM review accepts a bad result] → the deterministic gates come first and must
  pass. Your review of `book.yaml` is always the final step.
- [A regex in `book.yaml` hangs the build] → length cap, match timeout, and a
  "must match" check (D3).
- [Line-number anchors break if `book.txt` is edited] → the source hash check refuses to
  build and asks you to run `init` again.
- [A cover's licence is misread] → only machine-readable licences on the allow-list are
  accepted. The credit is required, and `build` stops if it is missing.
- [LLM cost per book] → excerpts only. Each run logs its token usage, and the iteration
  cap bounds the cost.
- [Heuristics tuned on 5 samples overfit] → test fixtures from each sample, plus keep
  tests for every drop rule (guide §7). Anthologies are explicitly not tuned.

## Open Questions

- ~~Which CC0 museum API to use as the second cover source.~~ Resolved by the spike: the
  Met (D11).
- The exact thresholds for paragraph-length outliers. They will be tuned against the
  sample books.
