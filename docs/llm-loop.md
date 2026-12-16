# The LLM loop of `gutenpub init`

`gutenpub init` first drafts `book.yaml` with heuristics, then refines it with Claude:

```
plan  ->  [ gates -> review -> patch ]  x up to --max-iterations (default 5)
```

- **plan**: Claude gets the analysis facts, the heuristic draft and short excerpts, and returns a full `book.yaml`.
- **gates**: the book is built in memory and checked: config against the source, visible text, contents
  numbering, table of contents, paragraph shape, sections, the best-practices audit (see below), and
  EPUBCheck (`--no-check` to skip it).
- **review**: when no error that `book.yaml` can fix is left (gutenpub's own package faults do not block it).
  Claude reads the contents outline and excerpts of the cleaned book (lines named in earlier notes and hints,
  body edges, chapter openings, removed blocks, the longest paragraphs, leftover heading candidates), lists
  problems with line numbers, and answers every hint and open question.
- **patch**: Claude returns a corrected `book.yaml`. A proposal that does not parse or does not match the
  source is rejected, the last valid `book.yaml` is kept, and the rejection is sent back as an issue.

Claude only ever edits `book.yaml`: regexes stay data, never code.

## Rules and lookups

Claude sees excerpts, never the whole book. Two things let it adapt to a book whose formatting
the heuristics do not know (change `add-book-rules`):

- **Lookups.** In any step, Claude may ask for `probes` (patterns run on the whole body; it gets
  back each one's match count and first 40 matches with two lines of context) or for `show`
  (line spans, 400 lines a round). The step is then asked again with the results, at most twice;
  these rounds do not count as iterations, and their tokens are counted with the step's. So a
  heading whose text Claude knows but whose line it has not seen is found, never guessed.
- **Rules.** Claude may add a line rule, or override a built-in one, in `book.yaml` (`rules`; see
  `docs/book-yaml.md`, Rules). The loop runs the new rule set on the whole body and rewrites the
  entries rules made (`rule:` field) from the matches; entries Claude wrote itself are kept.
  Built-in rule entries always come from the current file, so a pattern retyped while copying
  `book.yaml` cannot drift. The next review is shown each rule written for the book and the
  lines it matched. An override that matches fewer lines than the built-in rule it replaces
  raises a hint (`line N: rule … (override) matches …`), which the review must answer.

`init --force` on a book that already has `rules` starts from the recorded rules, not the
library's current ones; `--refresh-rules` takes the library's.

After the loop, two short calls handle the cover (see `docs/book-yaml.md`, Cover):

- **cover_queries**: Claude suggests searches (the book's original illustrators, editions, subjects).
- **cover_pick**: Claude sees thumbnails of up to 5 open-licence candidates and returns the choice,
  an optional crop around the illustration of a page scan, and whether the artwork already shows
  the title. It answers "none" when nothing clearly fits, and the cover is then typographic.

These two calls use a short system prompt of their own and add a few thousand tokens per book.
`gutenpub cover <slug>` runs them again without touching the rest of `book.yaml`.

## Stopping

| Reason | When |
|---|---|
| `converged` | the gates pass and the review finds nothing |
| `no_progress` | the same issues come back twice in a row |
| `max_iterations` | the limit is reached; the open issues go into the `book.yaml` header |
| `llm_error` | an API call failed (credentials, credit balance, network). The draft is kept and the error is printed |

## Verdict

Every `init` and `make` ends with one line, also written at the top of `book.yaml`:

| Verdict | Meaning |
|---|---|
| `READY` | Claude reviewed the book and found nothing left (warnings it dismissed are listed with their reason) |
| `REVIEW NEEDED` | Claude's review left issues unfixed or hints unanswered; they are listed in `book.yaml` |
| `NOT REVIEWED` | heuristics only (no credentials, `--no-llm`, or every call failed) |
| `NOT READY` | a gate error is left, such as contents out of order, or gutenpub made a faulty EPUB; exit status 3 |

The `toc_numbering` gate catches contents that would read out of order: a label repeated, or
numbers going back (`Chapter XII` then `Chapter I`) within one list. That usually means an
anthology whose stories were flattened; the fix is one entry per story under `structure.works`.
`build` runs the same check and exits with status 3 if it fails.

## Dismissed warnings and open questions

A deterministic check can be wrong for a particular book. The patch step may then **dismiss**
the warning with a reason instead of bending `book.yaml` to silence it. The warning is not
raised again in the run, and `book.yaml` lists it under "Warnings Claude dismissed", which the
verdict also mentions (`READY: … (1 warning(s) dismissed with a reason; see book.yaml)`).
Errors, review findings and package faults cannot be dismissed.

The plan and patch steps note what they changed and what they could not check. Every later
review is shown all these notes with excerpts of the source lines they name, and answers the
open questions. The notes end up in the `book.yaml` header under "Claude's notes". The
heuristic draft's own notes are listed for review only when no LLM reviewed the book.

The review answers every hint and open question in a structured list: `accepted` with a reason,
or `issue` when it reports a problem. The answers are written to `book.yaml` under "Review
answers". A hint of the final book that no answer mentions is listed as not answered, and the
verdict is REVIEW NEEDED, so a silent "fine" cannot hide a skipped question.

## Best-practices audit

Every iteration renders the EPUB from the current `book.yaml` and audits it (`audit.py`), and
`build` audits the EPUB it wrote. So a fault found anywhere is fixed in `book.yaml`, the book
is rebuilt, and the whole check runs again.

| Finding | Example | What happens |
|---|---|---|
| book fault (`leftover`) | "CHAPTER XII" printed as a paragraph; Project Gutenberg text in a chapter | sent to the patch step with its source line |
| hint | a chapter 4× the median length, or under 150 words; a transcriber's note kept; an indented passage (verse, a song, a letter, a footnote) printed as ordinary paragraphs, with the block kind its line widths point to: `quote` when its lines run to the wrap width (the plain text wrapped it like prose), `verse` or `letter` when they stop short | given to the review, which must answer it: `accepted` with a reason, or an issue to patch |
| package fault (`package`) | a page without `lang`, contents out of reading order, an inline `style` | a gutenpub bug: never sent to Claude, listed in `book.yaml`; an error makes the verdict NOT READY |

The review is also given the book's numbers (pages, words in body matter, contents entries,
shortest and longest chapter) and a checklist: complete, clean, structured, described.
`build` prints `best-practices audit: N error(s), N warning(s), N hint(s)` and exits with
status 3 on an audit error.

## Settings

| Setting | Default | How |
|---|---|---|
| Credentials | | `ant auth login`, or `ANTHROPIC_API_KEY` in the environment or in `.env` (see `.env.example`) |
| Model | `claude-opus-5-5` | `--model` or `GUTENPUB_MODEL` |
| Effort | `high` | `GUTENPUB_EFFORT` (`low` to `max`) |
| Rounds | 5 | `--max-iterations` |
| Skip the LLM | | `--no-llm` |

Requests use server-side refusal fallbacks (`fallbacks: "default"`): if the model declines a request, the
API retries it on another model. The system prompt, which contains the `book.yaml` JSON schema, is cached.

## Inspecting a run

Each round is saved in `books/<slug>/.init/iter-NN/`:

- `book.yaml`: the configuration checked in that round;
- `gates.json`: the gate report, with the audit's numbers and hints;
- `issues.json`: gate issues plus the review's issues;
- `usage.json`: the tokens of that round (the plan or patch call that wrote its `book.yaml`, and its review;
  the rounds add up to the total in `summary.yaml`), that call's notes and the review's answers.

`books/<slug>/.init/summary.yaml` holds the rounds, the stop reason, the model, the total tokens, the issues
left and the dismissed warnings.

## Measured runs (2026-12-15, `claude-opus-5-5`, effort `high`)

| Book | Lines | Rounds | Calls | Input | Cache write | Cache read | Output | Time |
|---|---|---|---|---|---|---|---|---|
| The Gods of Mars | 9,700 | 1 (converged) | 2 | 16,436 | 9,247 | 0 | 2,290 | 27 s |
| Voyage au centre de la Terre | 10,600 | 1 (converged) | 2 | 16,690 | 0 | 9,247 | 3,134 | 38 s |
| Moby-Dick, first run | 22,000 | 3 (no progress) | 6 | 116,517 | 9,581 | 19,162 | 22,335 | |
| Moby-Dick, after the D15 fixes | 22,000 | 2 (converged) | 4 | 89,027 | 9,778 | 9,778 | 14,366 | |
| Moby-Dick, with review answers (2026-12-16) | 22,000 | 3 (converged) | 6 | 121,791 | 10,120 | 20,240 | 25,331 | 4 min 48 s |
| Moby-Dick, hint names the block kind (2026-12-16) | 22,000 | 2 (converged) | 4 | 91,222 | 10,488 | 10,488 | 16,381 | 2 min 56 s |

That is roughly US$0.10–0.20 for a novel that converges at once, and US$0.70–1 for Moby-Dick. A book that
needs patches costs about one extra review and patch call per round. The Moby-Dick runs are discussed in the
design notes (D15).

What the loop changed against the heuristic drafts:

- Verne: the cryptogram (lines 705–708) and the instrument log (4203–4206) became `preformatted` blocks,
  chapter labels became "Chapitre I"…, and the `fr` typography profile was set.
- Gods of Mars: the draft was confirmed; four all-caps lines (signatures and names) were rightly left as body
  text, and the chapter XVIII title took the source's curly apostrophe.

Both books then built with EPUBCheck reporting 0 errors and 0 warnings.

The plan and review calls each write their own cache entry because their output schemas differ; the next
book reuses both, which is why Verne shows only cache reads.
