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

### Requirement: LLM review uses targeted excerpts
The LLM review SHALL receive targeted excerpts (chapter openings, removed blocks,
paragraph-length outliers, borderline heading candidates), not the whole book.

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
issues and the LLM token usage under `books/<slug>/.init/`, and SHALL print a summary.

#### Scenario: Inspect a run
- **WHEN** `init` finishes after 3 iterations
- **THEN** `.init/` contains three iteration folders and the summary shows total tokens and the remaining issues
