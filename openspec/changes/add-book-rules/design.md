# Design

## Context

See proposal.md (Why) for the *Call of Cthulhu* failure. The relevant current state:

- `headings.py` holds the heading patterns as module constants (`CHAPTER_WORD_RE`,
  `PART_WORD_RE`, `ROMAN_ALONE_RE`, `NUMBER_ALONE_RE`, plus the caps-line test). `_classify`
  tries them in a fixed order, and `best_chapter_sequence` keeps the longest counting run of
  one kind.
- `book.yaml` already accepts patterns as data in one place: `drop[].pattern`. The safety
  checks are the D3 rules in the pipeline change (length, compilation, a 50 ms timeout per
  line, at least one match).
- The LLM sees only excerpts (pipeline D7). `patch_excerpts` shows ±6 lines around each
  issue's line. `cited_lines` drops spans longer than `MAX_CITED_SPAN`. Neither step
  lets the LLM ask for text it has not seen. The system prompt forbids line numbers it has
  not seen, which is correct and stays.
- `build` reads only line numbers (pipeline D5). This design keeps that.

## Goals / Non-Goals

**Goals:**
- Any line-matching behaviour of `init` can be adapted for one book through data in
  `book.yaml`, by the LLM or by hand.
- The LLM can always turn "I know the text" into "I know the line", within a budget.
- Re-running `init` on a book gives the same result even after the library changes.

**Non-Goals:**
- Changing the built-in heading patterns. A `_N. Title._` built-in rule (and the
  "ends with a period" filter of the short-line excerpt probe) can follow later as a library
  change. Here the regression is solved through the rule mechanism, so the heuristic-only
  fallback still misses that form.
- Rules at build time, and rules that rewrite text.
- Rules for things other than whole lines (inline emphasis, typography).

## Decisions

### R1. A rule registry replaces the pattern constants
A new module holds `Rule(id, kind, pattern, level)` entries and a `RULES_VERSION` string.
Heading rules use named groups: `num` (required), plus `title` and `word` (optional).
`_classify` iterates over the *effective* rule set instead of the constants, so a built-in
rule and an override run through the same code. The caps-line test and the isolation checks
(blank line above) stay in code, as preconditions a rule can't turn off. Those checks
are what stop a rule from turning ordinary prose into headings.
*Alternative:* keep the constants and add a separate "extra patterns" pass. Rejected: an
override then has nothing to replace, and two code paths would drift apart.

### R2. Rules run in `init` only; their matches become line numbers
This is the user's choice (option A in the exploration). The analysis runs the effective
rules, and the existing sequence logic picks the chapters. The result is written as ordinary
`structure`/`drop`/`blocks` entries with a `rule:` field. `build` and pipeline D5 are
unchanged.
*Alternative:* live rules at build time. Rejected: there would be two sources of truth (the
pattern and the line list), and `build` would stop being a pure function of fixed line numbers.

### R3. Rule-sourced entries are regenerated; other entries are kept
When the rule set changes, the loop removes every entry whose `rule` names a changed or
removed rule, then inserts the new matches. Entries without `rule` (hand-written, or written
directly by the LLM) are kept. If a rule-sourced entry lands on the same line, the rule wins
and a note records the replacement. This lets the LLM fix a whole class of headings with one
rule, without erasing the one-off fixes it made elsewhere.

### R4. The full effective rule set is recorded, with a version stamp
`book.yaml` records every rule, including zero-match built-ins, with its full pattern. That
is 10–15 entries, which keeps one readable picture of the book's rules. On re-init the
recorded set is the starting set. `init --refresh-rules` replaces `builtin` entries with the
library's and keeps `override`/`added` entries. A stale version only produces a report line,
never an error.
*Alternative:* record only overrides and additions. Rejected: a re-init after a library
change would silently change the book, which is the drift the user wants to prevent.

### R5. Probes and line spans are lookups inside one step
The plan, review and patch answers gain optional `probes` (patterns) and `show` (line spans)
fields. When an answer carries lookups and no final result, the loop resolves them against
the whole body and asks again, with the results added as excerpts. A step may do at most 2
lookup rounds. These rounds do not count as loop iterations.
Budgets: 40 matches per probe (each with ±2 lines of context), 400 lines of spans per round.
Every probe pattern goes through the same safety checks as a rule. It also has a total time
budget for the whole body (for example 2 s), not just a per-line timeout.
*Alternative:* native tool use in the API call. It could come later, but it would change
`llm.py`'s single structured-answer contract. JSON fields reuse the existing schema and
validation path.

### R6. The review gets a "rules and what they matched" section first
For each `override`/`added` rule, `review_excerpts` adds the reason, the count and the
matched lines (capped). It goes right after the contents outline, so the excerpt budget
can't drop it. This is how answer 4 from the exploration ("the result is reviewed after it's
applied") is met. An override that matches fewer lines than the built-in rule it replaces
becomes an audit hint. The existing "review answers every hint" requirement then makes it
block a READY verdict until the review answers it.

### R7. Prompts
`system.md` keeps "use only line numbers you have seen" and adds: if you know the text but
not the line, probe for it. `plan.md` and `patch.md` describe the rule fields and when to
prefer a rule (a repeated form) over a single entry (a one-off). The JSON schema handed to
the LLM gains the `rules`, `probes` and `show` fields.

### R8. Regression fixtures are simulated
The project's tests use invented books (commit 0e87d7c). Two fixtures are added:
- `cthulhu-like`: a short story with the real heading lines `_1. The Horror in Clay._`,
  `_2. The Tale of Inspector Legrasse._` and `_3. The Madness from the Sea._`, laid out as in
  PG 68283 (four blank lines above; one below the first heading, two below the others),
  with invented prose, and enough of it that headings 2 and 3 fall outside the opening
  excerpt.
- `mixed-headings`: chapters written `1. ...`, `2. a chapter`, `__Chapter 3__`.

The loop tests use the scripted client. A test first replays the original failure (no rule,
no probe: only chapter 1) to show the fixture reproduces the bug. It then runs the probe and
rule-patch script and checks that there are three chapters.

## Risks / Trade-offs

- [An LLM rule is too broad, e.g. it matches numbered lists in the text] → The isolation
  preconditions (R1), the counting-run filter, and the review's view of every match (R6).
- [A probe on a 10,000-line book is slow or hits catastrophic backtracking] → A per-line
  timeout plus a whole-body time budget per probe. A timed-out probe returns an error to the
  LLM instead of failing the loop.
- [Lookup rounds add tokens and latency] → A cap of 2 rounds per step and fixed match and
  line budgets. Usage from lookups is counted in the token report.
- [R3 regeneration drops a node the LLM meant to keep] → Only entries tagged with a changed
  rule are regenerated, and every same-line replacement is written to the notes.
- [Recorded rules hide library improvements] → The stale-version report line and
  `--refresh-rules`.

## Migration Plan

`rules` and `rule` are optional, so existing `book.yaml` files validate and build
unchanged. A book picks up the mechanism at its next `init`. This change is archived after
`add-gutenberg-epub-pipeline`, because its deltas are ADDED requirements on capabilities that
the pipeline change creates.
