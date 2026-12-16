# Spec Delta

## Purpose

Drafts the best `book.yaml` for a downloaded Gutenberg text. Heuristic analysis is
combined with an LLM loop (plan, check, patch) that tunes the configuration until the
result is acceptable or the loop stops.

## ADDED Requirements

### Requirement: Book workspace creation
`init` SHALL take a path to a Gutenberg `.txt` file, derive a slug from the title, and
create `books/<slug>/` containing a copy of the source as `book.txt` and the drafted
`book.yaml`. It SHALL refuse to overwrite an existing `book.yaml` unless forced.

#### Scenario: New book
- **WHEN** the user runs `init` on `The Gods of Mars (Edgar Rice Burroughs).txt`
- **THEN** `books/the-gods-of-mars/` contains `book.txt` and `book.yaml`

#### Scenario: Existing config protected
- **WHEN** `books/<slug>/book.yaml` already exists and `--force` is not given
- **THEN** `init` stops without changing any file and says so

### Requirement: Header metadata extraction
`init` SHALL read the title, author, language, release date and ebook number from the
Gutenberg header, and SHALL locate the body between the START and END markers.

#### Scenario: Standard header
- **WHEN** the header contains `Title: The Gods of Mars` and `Release date: May 1, 1993 [eBook #64]`
- **THEN** `book.yaml` has that title and Gutenberg ebook number 64

#### Scenario: Missing markers
- **WHEN** the START or END marker is absent
- **THEN** `init` reports the missing marker and drafts body bounds from heuristics, marking them for review

### Requirement: Heuristic-only fallback
When no LLM is available, `init` SHALL still write a valid `book.yaml` drafted by
heuristics alone, and SHALL warn that the LLM loop was skipped.

#### Scenario: No API key
- **WHEN** `init` runs without LLM credentials
- **THEN** a schema-valid `book.yaml` is written and the output warns that it is heuristic-only

### Requirement: Iterative refinement loop
With an LLM available, `init` SHALL plan an initial `book.yaml`, then repeat: run the
cleanup, check the result, and have the LLM patch `book.yaml` from the issues found. The
LLM SHALL only modify `book.yaml`.

#### Scenario: Issue fixed in a later iteration
- **WHEN** the review in iteration 1 reports that the table of contents is treated as chapter text
- **THEN** iteration 2 runs with a patched `book.yaml` that removes the table-of-contents block, with a reason

#### Scenario: Invalid patch
- **WHEN** the LLM returns a `book.yaml` that fails validation
- **THEN** the validation errors are fed back as issues for the next iteration and the previous valid `book.yaml` is kept

### Requirement: Deterministic gates before LLM review
Each iteration SHALL run deterministic checks before any LLM review: schema validity,
the visible-text check, chapters in order and consistent with any detected table of
contents, paragraph-length outliers, and a 0-error epubcheck.

#### Scenario: Gate failure reported
- **WHEN** a detected table of contents lists 22 chapters and the structure contains 21
- **THEN** the gate report records the mismatch as an issue for that iteration

#### Scenario: Contents out of order
- **WHEN** the chapters of several stories are in one list, so "Chapter XII" is followed by "Chapter I"
- **THEN** the gates report a `toc_numbering` error, the review is skipped and the next step is a patch that groups the stories under `structure.works`

### Requirement: Best-practices audit in the loop
Each loop iteration SHALL render the EPUB from the current `book.yaml`, audit it against the
EPUB 3 best practices gutenpub follows, and audit the cleaned text for faults `book.yaml` can
fix (Project Gutenberg text left in the book, a chapter heading printed as a paragraph). Book
faults SHALL go to the patch step, so the book is adjusted, rebuilt and evaluated again.

#### Scenario: Missed heading fixed and re-evaluated
- **WHEN** "CHAPTER III" is printed as a paragraph because `book.yaml` lists only two chapters
- **THEN** the audit reports it with its line, the patch step adds the chapter, and the next iteration rebuilds, audits and reviews the book again before the loop converges

### Requirement: Package faults are gutenpub faults
Faults in the rendered EPUB package (metadata, table of contents, landmarks, language,
inline styles, alternative text, heading levels, CSS) SHALL be reported as gutenpub faults
and SHALL NOT be sent to the LLM.

#### Scenario: Package fault reported, not patched
- **WHEN** the rendered EPUB lacks required package metadata
- **THEN** the fault is not sent to the LLM and the verdict is NOT READY, naming it as a gutenpub fault rather than a `book.yaml` problem

### Requirement: Audit hints for the review
Suspicions that may be correct (a chapter far longer or shorter than the median, a
transcriber's note kept) and the book's numbers (pages, words, contents entries) SHALL be
given to the review as hints, with a checklist for a complete, clean, structured and
described book; the review reports a hint only when the excerpts confirm it.

#### Scenario: Hint given to the review
- **WHEN** a transcriber's note is kept at the end of the book
- **THEN** the review input lists it as a hint, and it is not by itself an issue for the patch step

#### Scenario: Indented passage hint names the block kind
- **WHEN** an indented passage is printed as paragraphs and its lines (but each stanza's last) run to the plain text's wrap width
- **THEN** the hint says its line breaks are the plain text's wrapping and to use a `quote` block; when its lines stop short of the wrap width, the hint says `verse` or `letter` keep them

### Requirement: Dismissing a wrong warning
The patch step SHALL be able to dismiss a deterministic warning that is wrong for the book,
with a reason, instead of changing `book.yaml` to silence it. A dismissed warning SHALL NOT be
raised again in that run and SHALL be listed with its reason in the `book.yaml` header and in
the verdict. Errors, review findings and package faults SHALL NOT be dismissible.

#### Scenario: False warning dismissed
- **WHEN** the contents check misreads the plain-text contents list and Claude dismisses its warning with a reason
- **THEN** the next iteration does not raise it, the run converges, and the verdict is READY with the dismissal listed in `book.yaml`

#### Scenario: Dismissal refused
- **WHEN** the patch step tries to dismiss a review finding or an error
- **THEN** the dismissal is refused in a note and the issue stays open

### Requirement: Open questions reach the review
The notes of the plan and patch steps SHALL be passed to every later review, with excerpts of
the source lines they and the audit's hints name, so each open question is answered. The
notes SHALL be written to the `book.yaml` header. Once Claude has reviewed the book, the
heuristic draft's notes SHALL NOT be listed for review, as they describe the draft, not the
final `book.yaml`.

#### Scenario: Verse question answered
- **WHEN** the plan notes that the hymn at lines 2280-2296 may deserve a verse block
- **THEN** the review is shown that note and those lines, and reports an issue if the hymn is printed as prose

#### Scenario: Stale draft notes left out
- **WHEN** the heuristic draft noted text kept before the first heading and Claude reviewed the book
- **THEN** that note is not in the `book.yaml` header; without an LLM review it is

### Requirement: The review answers every hint
The review SHALL answer each hint of the audit and each open question in the notes, as
`accepted` with a reason or as an `issue` it reports. The answers SHALL be written to the
`book.yaml` header. A hint of the final book that no answer mentions SHALL be listed for review
and SHALL make the verdict REVIEW NEEDED.

#### Scenario: Hint left unanswered
- **WHEN** the audit hints that lines 2280-2296 are indented but printed as paragraphs and the review returns no answer for them
- **THEN** `book.yaml` lists the hint as not answered and the verdict is REVIEW NEEDED

#### Scenario: Hint accepted with a reason
- **WHEN** the review answers that hint `accepted` with a reason
- **THEN** the answer is written to the `book.yaml` header and the verdict can be READY

### Requirement: LLM review uses targeted excerpts
The LLM review SHALL receive targeted excerpts (the contents as the reader will see them,
chapter openings, removed blocks, paragraph-length outliers, borderline heading candidates), not
the whole book, and SHALL be asked to check that the contents read in order.

#### Scenario: Review input bounded
- **WHEN** a 10,000-line book is reviewed
- **THEN** the review request contains only the selected excerpts and their line numbers

### Requirement: Loop stopping rules
The loop SHALL stop when no gate fails and no issues remain, when the same issues repeat
in two consecutive iterations, or after 5 iterations (configurable).

#### Scenario: Converged
- **WHEN** iteration 3 has no gate failures and the review reports no issues
- **THEN** the loop stops and iteration 3's `book.yaml` becomes the final one

#### Scenario: No progress
- **WHEN** iterations 2 and 3 report the same issues
- **THEN** the loop stops and the final `book.yaml` lists the remaining issues in its header comment

### Requirement: Iteration history
`init` SHALL save, for each iteration, the `book.yaml` used, the gate report, the review
issues and the LLM token usage under `books/<slug>/.init/`, and SHALL print a summary. An
iteration's usage SHALL count the plan or patch call that wrote its `book.yaml` and its review,
so the iterations add up to the run's total.

#### Scenario: Inspect a run
- **WHEN** `init` finishes after 3 iterations
- **THEN** `.init/` contains three iteration folders and the summary shows total tokens and the remaining issues

### Requirement: One-command pipeline
`gutenpub make <file.txt>` SHALL run `init` (including the LLM loop and cover search when
available) and then `build` with validation, keeping an existing `book.yaml` unless `--force`
is given.

#### Scenario: From text file to EPUB
- **WHEN** the user runs `gutenpub make gods-of-mars.txt` on a new book
- **THEN** `books/the-gods-of-mars/` and `build/the-gods-of-mars/the-gods-of-mars.epub` are created and the report shows the EPUBCheck result

#### Scenario: Verdict reported
- **WHEN** `init` or `make` finishes
- **THEN** it prints one verdict, also written as the first line of the `book.yaml` header: READY (reviewed by Claude, nothing left), REVIEW NEEDED (Claude reported issues it did not fix), NOT REVIEWED (heuristics only) or NOT READY (gate errors or gutenpub package faults left), and exits with status 3 when NOT READY

#### Scenario: Hand edits kept
- **WHEN** `books/<slug>/book.yaml` already exists and `--force` is not given
- **THEN** `make` builds from it without running `init`
