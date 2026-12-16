# Tasks

## 1. Project setup

- [x] 1.1 Create the uv project (`pyproject.toml`, `src/gutenpub/`, `tests/`) with a `gutenpub` console entry point (typer). Verify that `uv run gutenpub --help` lists the `init` and `build` commands (stubs).
- [x] 1.2 Add dependencies (pydantic, regex, pyyaml, pillow, ebooklib, httpx, anthropic, typer; pytest as a dev dependency). Verify that `uv sync` succeeds and `uv run pytest` runs (0 tests).
- [x] 1.3 Add `.gitignore` (`build/`, `*.epub`, `__pycache__/`, `.venv/`) and a Makefile with `init`, `build`, `check`, `test` and `clean` targets taking a `BOOK=<slug>` variable. Verify that `make test` runs pytest.
- [x] 1.4 Copy the five sample books from `../gutenpub/books/` to `tests/fixtures/books/` and cut small fixture excerpts (header, CRLF+BOM, roman-numeral heading, `CHAPTER I.` heading, plain-text TOC, French dialogue, `_italics_` across lines, `[Illustration: …]`). Verify that the fixture files exist and that `file` reports the BOM and CRLF where expected.

## 2. book.yaml configuration (spec: book-config)

- [x] 2.1 Implement the Pydantic models for `book.yaml`: `meta`, `source` (path, hash), `body` bounds, `structure` tree (works > parts > chapters, plus front and back), `drop[]` with a required `reason`, line-preserving `blocks[]`, `typography`, `illustrations`, `cover`. Verify with tests that a valid flat novel loads and that wrong types report the field path.
- [x] 2.2 Implement filling in implicit levels (one untitled work, no parts) and validation of order and overlap in line space. Verify the flat-novel, novel-with-parts, out-of-order-chapter and line-beyond-source scenarios with tests.
- [x] 2.3 Implement source hash binding (SHA-256 of the normalised source). Verify with a test that editing `book.txt` makes loading fail with the "run init again" message.
- [x] 2.4 Implement regex safety: a length cap, compilation with `regex`, a match timeout, and a must-match-a-body-line check. Verify the scenarios (doesn't compile, matches nothing, too slow) with tests, including a catastrophic-backtracking pattern.
- [x] 2.5 Add the `gutenpub schema` command that prints the JSON Schema, and document the `book.yaml` format with a commented example in `docs/book-yaml.md`. Verify that the command's output parses as JSON and that the documented example validates in a test.

## 3. Text cleanup to blocks (spec: book-cleanup)

- [x] 3.1 Implement source reading and normalisation (strip the BOM, convert CRLF/CR to LF, 1-based line space) and slicing to the body bounds. Verify with a test on the Gods of Mars fixture: no `\r`, line 1 is the header, and the licence is absent after slicing.
- [x] 3.2 Define the block model (heading, paragraph, verse/line block, break, caption) and implement splitting the body by the structure tree into chapters, removing the source heading lines. Verify the roman-numeral heading scenario (Verne line 58) with a test.
- [x] 3.3 Implement recorded removals from `book.yaml` (line ranges and patterns), keeping a removal log with lines and reasons. Verify with a test that the plain-text TOC removal is absent from the output and present in the log.
- [x] 3.4 Implement paragraph reconstruction (split on blank lines, join wrapped lines, collapse inner spaces) and line-preserving blocks for verse and letters. Verify the hard-wrapped paragraph and poem-kept scenarios with tests.
- [x] 3.5 Implement `_emphasis_` conversion, including spans across wrapped lines, and keep unpaired underscores. Verify with tests on the `_Traité … transcendante_,` fixture and an unpaired-underscore case.
- [x] 3.6 Implement illustration placeholders (remove them, or turn them into a caption block when configured). Verify both modes with tests on the `[Illustration: …]` fixture.
- [x] 3.7 Implement the visible-text check (whitespace and emphasis markers removed, source minus recorded removals) and difference reporting with chapter and line. Verify with tests that normalising produces no difference and that an injected dropped line is reported.
- [x] 3.8 Implement the `en` and `fr` typography profiles (fr: NBSP inside « », NNBSP before ; : ! ?, collapse double spaces; en: curly quotes and apostrophes, `--` to an em dash), applied after the check, with each profile listing the replacements that change characters. Verify the French spacing and English quotes scenarios with tests, and document the profiles in `docs/typography.md`.

## 4. Offline build: preview and EPUB (spec: book-build)

- [x] 4.1 Implement HTML rendering of blocks to XHTML pages (one page per chapter, part divider pages only for explicit parts) and the preview in `build/<slug>/html/` with an index and previous/next navigation plus `preview.css`. Verify with a test that every page is reachable in reading order, and check it by hand in a browser.
- [x] 4.2 Implement the front and back matter pages: title page, rights page (public domain, Gutenberg ebook number, cover credit), short contents page, colophon (method, typography profile, number of removals). Verify the cover-credit scenario with a test.
- [x] 4.3 Implement the EPUB writer: spine order, nested nav from the tree without implicit levels, landmarks, every page as `application/xhtml+xml`, metadata with a stable identifier, the reader-friendly stylesheet, and preview-only navigation removed. Verify with tests for the novel-without-parts spine, the parts-in-menu nesting and a stable identifier across two builds.
- [x] 4.4 Make the build deterministic (sorted output, fixed timestamps inside the archive except the build date, no randomness). Verify with a test that two builds produce byte-identical preview HTML.
- [x] 4.5 Wire `gutenpub build <slug>` with the build report (visible-text warnings, removals, epubcheck result, size) and `make check` running epubcheck, exiting non-zero on any error. Verify with a test that an injected epubcheck error gives a non-zero exit, and that `build` works with networking disabled (a test that blocks sockets).

## 5. Cover composition (spec: book-cover, build side)

- [x] 5.1 Implement cover composition with Pillow: 1600×2560, trimmed uniform borders, the image in the top ~64% without upscaling, a title and author band, a fallback chain of system fonts with a warning. Verify with tests on image size, border trimming and no upscaling of a small image.
- [x] 5.2 Implement the text-only cover and the full-page SVG cover page with cover-only CSS (restoring the `viewBox` case). Verify the no-candidates scenario and that epubcheck accepts the cover page.
- [x] 5.3 Make `build` refuse an image cover with a missing credit field. Verify the missing-credit scenario with a test.

## 6. Heuristic analysis and heuristic-only init (spec: book-init)

- [x] 6.1 Implement Gutenberg header parsing (title, author, language, release date, ebook number) and START/END detection, with a fallback flagged for review when markers are missing. Verify the standard-header and missing-markers scenarios on the five sample books.
- [x] 6.2 Implement the analyse probes: line-length statistics, heading candidates (`CHAPTER X.`, a lone roman numeral, short all-caps lines, `BOOK/PART/LIVRE/TOME`), plain-text TOC block detection, quote style, italics count, illustration markers, verse-like blocks. Also detect a heading's title on the following line (`CHAPTER I` / `THE PLANT MEN`) and match body headings to TOC entries. Verify with tests that Gods of Mars yields a TOC block of 22 `CHAPTER X. Title` entries, 22 body headings `CHAPTER X` each followed by its title line, and a `FOREWORD` front block, and that Verne yields lone-roman-numeral candidates.
- [x] 6.3 Implement the heuristic draft of `book.yaml` from the probes, and the workspace (`books/<slug>/book.txt`, slug from the title, refusal to overwrite without `--force`). Verify the new-book, existing-config-protected and no-API-key scenarios with tests.
- [x] 6.4 Implement the deterministic gates as a reusable function (schema, visible-text check, chapter order and match with the TOC, paragraph-length outliers, epubcheck) returning a structured report. Tune the outlier thresholds on the sample books. Verify the TOC-count-mismatch scenario with a test.
- [x] 6.5 Verify the heuristic-only pipeline end to end: `init` (without a key) then `build` on Gods of Mars and Voyage au centre de la Terre gives 0 epubcheck errors and 0 visible-text warnings. Record any manual `book.yaml` fixes that were needed as follow-up issues.

## 7. LLM refinement loop (spec: book-init)

- [x] 7.1 Implement the LLM client wrapper (Anthropic SDK, `ANTHROPIC_API_KEY`, model from `GUTENPUB_MODEL` or a flag, token usage tracking) and prompt files versioned in the package (plan, review, patch). Verify with a unit test using a fake client that prompts render and usage is recorded.
- [x] 7.2 Implement excerpt selection for review (chapter openings, removed blocks, paragraph outliers, borderline candidates, with line numbers) under a size cap. Verify the bounded-review-input scenario on the 10k-line Verne fixture.
- [x] 7.3 Implement the plan → run → gates → review → patch loop, including feeding invalid patches back as issues while keeping the last valid `book.yaml`. Verify the issue-fixed-later and invalid-patch scenarios with a scripted fake LLM.
- [x] 7.4 Implement the stopping rules (converged, same issues twice, max iterations default 5) and the `.init/iter-NN/` history (book.yaml, gate report, issues, tokens), plus a final `book.yaml` header comment and console summary. Verify the converged, no-progress and inspect-a-run scenarios with the fake LLM.
- [x] 7.5 Run the real loop on Gods of Mars and Verne with an API key. Verify that the loop stops on its own, the final `book.yaml` builds with 0 epubcheck errors, and the tokens per book are noted in `docs/llm-loop.md` (which also documents the loop and how to read `.init/`).

## 8. Cover search during init (spec: book-cover, init side)

- [x] 8.1 Spike: test the Wikimedia Commons search with licence metadata, and pick the CC0 museum API (Art Institute of Chicago, Met or Rijksmuseum). Verify by recording the chosen endpoints, licence fields and rate limits in design.md (resolving the open question).
- [x] 8.2 Implement the candidate search (Commons then the museum, search terms from the title, author and detected illustrator), the licence allow-list, polite HTTP (User-Agent without personal data, throttling, retry with back-off), and caching 3–5 candidates with `credits.yaml`. Verify the candidates-found and unknown-licence-rejected scenarios with recorded HTTP responses (no live network in tests).
- [x] 8.3 Implement the cover choice (LLM pick when available, otherwise the first candidate), write the credit into `book.yaml`, and document switching candidates in `docs/book-yaml.md`. Verify the credit-in-config and switch-candidate scenarios with tests.

## 10. One command and reading design (spec: book-init, book-build, book-cover)

- [x] 10.1 Add `cover.crop` and `cover.layout` to the schema; implement the LLM visual cover choice (thumbnails, crop, title-in-image) and apply crop and layout in the cover composer. Verify the page-scan-cropped and artwork-with-title scenarios with a scripted client and generated test images.
- [x] 10.2 Rework the stylesheet and chapter pages for book typography (indents, no-indent openers, small-caps lead-in, sink, rule, asterism breaks, title/part pages). Verify the chapter-opening scenario in tests, and visually in the browser preview.
- [x] 10.3 Add schema.org accessibility metadata and the cover text alternative. Verify the metadata-present scenario with EPUBCheck.
- [x] 10.4 Add `gutenpub make` and the `make book SRC=…` target. Verify the from-text-file and hand-edits-kept scenarios.
- [x] 10.5 Add the `toc_numbering` gate, the contents outline in the review input, the run verdict (printed, in the `book.yaml` header, exit 3 when not ready) and the build's contents check. Verify the contents-out-of-order and verdict-reported scenarios.
- [x] 10.6 Add the best-practices audit (`audit.py`): package audit of the rendered EPUB in every loop iteration and in `build`, content audit with book faults patched and hints for the review, the review checklist for completeness and best practices, creator refinements and front/body/back matter on every page. Verify the missed-heading, package-fault and audit-fails-build scenarios, and rebuild the five sample books with 0 audit errors.
- [x] 10.7 Apply the Moby-Dick lessons: contents entries wrapped onto two lines and long contents lists dropped whole, warnings dismissed with a reason by the patch step (listed in `book.yaml` and the verdict), heuristic notes left out once Claude reviewed the book, plan/patch notes and cited lines passed to every review, and the indented-passage hint. Verify the false-warning-dismissed, dismissal-refused, verse-question-answered and stale-draft-notes scenarios.
- [x] 10.8 Add the `quote` block kind (set apart, reflowed per stanza), keep `preformatted` blocks exactly, and have the review answer every hint and open question (answers in `book.yaml`, an unanswered hint makes the verdict REVIEW NEEDED). Set the blocks of Moby-Dick (hymn, songs, footnote) and Verne (cryptograms, inscription, footnotes). Verify the quote, cipher and hint-answer scenarios.
- [x] 10.9 Name the block kind in the indented-passage hint from the line widths (`quote` when the lines run to the wrap width), give the same test in the system, review and patch prompts, and count the plan or patch call in each round's `usage.json`.
- [x] 10.10 Keep Project Gutenberg's credits and licence (D16): a credits page after the cover, the full licence as back matter linked from it and listed in the contents, the rights page and colophon reworded. Verify the volunteers-credited and full-licence-included scenarios, and rebuild the five sample books with 0 EPUBCheck errors and 0 audit errors.
- [x] 10.11 Remove the browser preview (D17): `build` writes only the EPUB; drop `write_preview` and `preview.css`, and compare two EPUBs for the rebuild scenario. Verify the rebuild scenario with a test, and rebuild the sample books with 0 EPUBCheck errors.

## 9. Integration on the sample books

- [x] 9.1 Run `make init build check` on the three novels and the two short stories (Norton, Dick). Verify for each: 0 epubcheck errors, 0 visible-text warnings, and a spot check of the cover, contents page, chapter openings and French typography in the browser preview.
- [ ] 9.2 Read at least one book on a real e-reader and record any problems as follow-up issues. Verify that the issues list exists, or that "no issues" is noted in the change.
- [x] 9.3 Write `README.md` (install, `init`/`build` workflow, environment variables, where files live, link to `docs/`). Verify by following it from a fresh clone on one sample book.

## Workflow follow-up

- *Astounding Stories* (anthology): the tree schema copes. `init` now finds stories from their bylines (title, optional subtitle, `By Author`), looks for chapters inside each story (numbering restarts), and turns non-story entries of the magazine's contents list into back sections (Readers' Corner). Still open for a later change: the magazine front matter (masthead, contents list, guarantees) is kept untitled; decide whether to drop it or make it a front section.
- Archive the change once implementation is reviewed, then check that the five specs appear under `openspec/specs/`.
