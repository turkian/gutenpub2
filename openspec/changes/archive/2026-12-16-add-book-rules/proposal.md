# Proposal

## Why

`init` only recognises the heading forms its fixed regexes know, and the LLM sees only the
excerpts those heuristics choose. In *The Call of Cthulhu* (PG 68283) the headings are
`_1. The Horror in Clay._`, `_2. The Tale of Inspector Legrasse._` and `_3. The Madness from
the Sea._`. No built-in pattern matches them: the `_` italic markup comes first, and no kind
covers a number followed by a title. Chapter 1 was found only because line 60 falls inside the
"start of the body" excerpt. The review saw that chapters 2 and 3 were missing and knew their
text, but it had no way to find their lines. It asked for them in four patch rounds, and
the loop stopped at its iteration limit with the issue still open.

Books that mix forms, such as `2. chapter` next to `__Chapter 3__`, fail the same way. Adding
one more built-in regex per book does not scale. The process has to adapt to each book's
formatting.

## What Changes

- **Rule library with stable ids.** The built-in line patterns for headings, removals and
  block classification become named rules (`heading.chapter_word`, `heading.number_alone`,
  ...). A rule matches whole lines only. It never rewrites text.
- **Book rules in `book.yaml`.** A new `rules` section records the book's full effective rule
  set. Each entry has an `origin` (`builtin`, `override` or `added`), its pattern, the
  reason for any override or addition, and its match count. The set is stamped with the
  library's rules version. On a re-run of `init`, the recorded set takes priority over the
  library, so the result does not drift when the library changes. A separate refresh option
  takes the library's current rules.
- **The LLM can write rules.** In review and patch, the LLM may override a built-in rule by id
  or add a new one. All patterns go through the existing safety checks.
- **Rules run in `init` only.** A rule's matches are turned into line-anchored entries in
  `structure`, `drop` and `blocks`, and each entry names the rule that produced it.
  `build` does not change: it reads line numbers, as before.
- **Probes and wider context.** When the excerpts do not show what the LLM needs, it may send
  a probe: a pattern that the loop runs on the whole body, returning every match with its
  context. It may also ask for specific line spans, within a budget. The LLM sees the
  matches of its hypothesis, never the whole book.
- **Rule results are reviewed.** After a rule is applied, the review is shown what each
  non-built-in rule matched. A hint is raised when an override matches fewer lines than the
  built-in it replaces.
- **Regression test** built on a simulated short story with *Call of Cthulhu*-style
  `_N. Title._` headings, and a second simulated book that mixes heading forms.

Out of scope: rules that substitute or rewrite text (cleanup stays line-level, so the
visible-text check is unchanged), rules that run at build time, and LLM-generated code.

## Capabilities

### New Capabilities
- `book-rules`: the named rule library, how built-in and book rules merge (override by id,
  add), how rule matches become line-anchored entries, and how the recorded rule set guards
  against drift.

### Modified Capabilities
- `book-config`: `book.yaml` gains a `rules` section with a rules-version stamp. Structure
  nodes, removals and blocks gain an optional `rule` provenance field. Recorded built-in
  rules may have zero matches.
- `book-init`: the loop accepts rule changes, probes and line-span requests from the LLM.
  It resolves them against the whole body and shows the review what each rule matched.

These capabilities are defined by the in-progress change `add-gutenberg-epub-pipeline`,
which has not been archived yet. This change therefore states its behaviour as ADDED
requirements, and it SHALL be archived after `add-gutenberg-epub-pipeline`.

## Impact

- Code: `headings.py` (patterns become library rules), a new rule registry module,
  `analyse.py` (runs the effective rule set), `config.py` (the `rules` section and `rule`
  fields), `loop.py` and `excerpts.py` (probes, line-span requests, rule-match excerpts),
  `prompts/plan.md`, `review.md`, `patch.md` and `system.md`, `init.py` (re-init and
  refresh).
- Docs: `docs/book-yaml.md` (the Rules section) and the design notes (an extension of D2).
- Tests: new fixtures under `tests/fixtures/books/` (the `_N. Title._` story and the
  mixed-form book), plus loop tests with the scripted client.
- Existing `book.yaml` files stay valid: `rules` is optional, and a book without it uses the
  library rules.
