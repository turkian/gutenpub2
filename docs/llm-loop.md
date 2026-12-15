# The LLM loop of `gutenpub init`

`gutenpub init` first drafts `book.yaml` with heuristics, then refines it with Claude:

```
plan  ->  [ gates -> review -> patch ]  x up to --max-iterations (default 5)
```

- **plan**: Claude gets the analysis facts, the heuristic draft and short excerpts, and returns a full `book.yaml`.
- **gates**: the book is built in memory and checked: config against the source, visible text, table of
  contents, paragraph shape, sections, and EPUBCheck (`--no-check` to skip it).
- **review**: only when the gates pass. Claude reads excerpts of the cleaned book (body edges, chapter
  openings, removed blocks, the longest paragraphs, leftover heading candidates) and lists problems with line
  numbers.
- **patch**: Claude returns a corrected `book.yaml`. A proposal that does not parse or does not match the
  source is rejected, the last valid `book.yaml` is kept, and the rejection is sent back as an issue.

Claude only ever edits `book.yaml`: regexes stay data, never code.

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
| `READY` | Claude reviewed the book and found nothing left |
| `REVIEW NEEDED` | Claude reported issues it could not fix; they are listed in `book.yaml` |
| `NOT REVIEWED` | heuristics only (no credentials, `--no-llm`, or every call failed) |
| `NOT READY` | a gate error is left, such as contents out of order, or gutenpub made a faulty EPUB; exit status 3 |

The `toc_numbering` gate catches contents that would read out of order: a label repeated, or
numbers going back (`Chapter XII` then `Chapter I`) within one list. That usually means an
anthology whose stories were flattened; the fix is one entry per story under `structure.works`.
`build` runs the same check and exits with status 3 if it fails.

## Best-practices audit

Every iteration renders the EPUB from the current `book.yaml` and audits it (`audit.py`), and
`build` audits the EPUB it wrote. So a fault found anywhere is fixed in `book.yaml`, the book
is rebuilt, and the whole check runs again.

| Finding | Example | What happens |
|---|---|---|
| book fault (`leftover`) | "CHAPTER XII" printed as a paragraph; Project Gutenberg text in a chapter | sent to the patch step with its source line |
| hint | a chapter 4× the median length, or under 150 words; a transcriber's note kept | given to the review, which reports it only if the excerpts confirm it |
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
- `gates.json`: the gate report;
- `issues.json`: gate issues plus the review's issues;
- `usage.json`: the tokens of that round and Claude's notes.

`books/<slug>/.init/summary.yaml` holds the rounds, the stop reason, the model and the total tokens.

## Measured runs (2026-12-15, `claude-opus-5-5`, effort `high`)

| Book | Lines | Rounds | Calls | Input | Cache write | Cache read | Output | Time |
|---|---|---|---|---|---|---|---|---|
| The Gods of Mars | 9,700 | 1 (converged) | 2 | 16,436 | 9,247 | 0 | 2,290 | 27 s |
| Voyage au centre de la Terre | 10,600 | 1 (converged) | 2 | 16,690 | 0 | 9,247 | 3,134 | 38 s |

That is roughly US$0.10–0.20 per book at list prices. A book that needs patches costs about one extra
review and patch call per round.

What the loop changed against the heuristic drafts:

- Verne: the cryptogram (lines 705–708) and the instrument log (4203–4206) became `preformatted` blocks,
  chapter labels became "Chapitre I"…, and the `fr` typography profile was set.
- Gods of Mars: the draft was confirmed; four all-caps lines (signatures and names) were rightly left as body
  text, and the chapter XVIII title took the source's curly apostrophe.

Both books then built with EPUBCheck reporting 0 errors and 0 warnings.

The plan and review calls each write their own cache entry because their output schemas differ; the next
book reuses both, which is why Verne shows only cache reads.
