# Tasks

## 1. Regression fixtures that reproduce the bug

- [x] 1.1 Add `tests/fixtures/books/cthulhu-like/` (design R8). It is a simulated short story with the headings `_1. The Horror in Clay._`, `_2. The Tale of Inspector Legrasse._` and `_3. The Madness from the Sea._`, laid out as in PG 68283 (centred; four blank lines above; one below heading 1, two below headings 2 and 3), with invented prose and enough of it that headings 2 and 3 fall outside the 60-line opening excerpt. Verify with a test that `find_candidates` returns no candidate for any of the three heading lines today.
- [x] 1.2 Add `tests/fixtures/books/mixed-headings/`, with chapters written `1. The First`, `2. a chapter` and `__Chapter 3__`. Describe both fixtures in `tests/fixtures/README.md`. Verify that the fixture files load through `Source`.
- [x] 1.3 Add a loop test that replays the original failure on `cthulhu-like` with the scripted client: the plan adds chapter 1 only, and the patches refuse to guess lines. Verify that it reports a single chapter and an open review issue. The test pins the bug and is later rewritten to assert the fix (task 6.2).

## 2. Rule library (spec: book-rules)

- [x] 2.1 Create the rule registry (design R1): `Rule(id, kind, pattern, level)`, ids `heading.chapter_word`, `heading.part_word`, `heading.roman_alone`, `heading.number_alone`, and a `RULES_VERSION`. Move the patterns out of `headings.py`. Verify with tests that the registry lists each rule with its kind and pattern, and that the whole existing test suite still passes unchanged.
- [x] 2.2 Make `_classify` iterate over an effective rule set (library merged with book rules by id), keeping the isolation and caps-line checks in code. Verify the "Override a built-in rule" and "Mixed heading forms in one book" scenarios with tests on the `mixed-headings` fixture.
- [x] 2.3 Add a test that fails when a built-in pattern changes and `RULES_VERSION` does not (a pinned hash of the built-in patterns). Verify that changing one pattern without bumping the version fails the test.

## 3. book.yaml rules and provenance (spec: book-config)

- [x] 3.1 Add the `rules` section to the Pydantic models (version, id, kind, origin, pattern, reason, matches). An `override`/`added` rule requires a reason, and a heading rule requires a `num` group. Verify the "Unknown origin", "Add a rule without a reason" and "Heading rule without a number group" scenarios with tests.
- [x] 3.2 Apply the existing regex safety checks to rule patterns, allowing zero matches for `builtin` only. Verify the "Unused built-in rule", "Unused added rule" and "Slow rule pattern" scenarios with tests.
- [x] 3.3 Add the optional `rule` field to structure nodes, `drop` entries and `blocks`, with a check that it names a recorded rule. Verify the "Provenance names a missing rule" and "Hand-written entry" scenarios, and that every existing fixture `book.yaml` still validates and builds unchanged.
- [x] 3.4 Document the Rules section in `docs/book-yaml.md` (fields, origins, provenance, re-init and refresh), with an example. Verify in a test that the documented example validates, and that `gutenpub schema` includes `rules`.

## 4. Applying rules in init (spec: book-rules, book-init)

- [x] 4.1 Run the effective rule set in the analysis, and turn the matches into line-anchored `structure`/`drop`/`blocks` entries tagged with `rule` (design R2). Verify the "Chapters materialised from a rule" scenario with a test, and "Build ignores rules" with a build test that edits a recorded pattern.
- [x] 4.2 Implement regeneration of rule-sourced entries when the rule set changes, keeping untagged entries and noting same-line replacements (design R3). Verify the "Override replaces its chapters" and "Hand-written node kept" scenarios with tests.
- [x] 4.3 Record the full effective rule set, with match counts and `RULES_VERSION`, in the final `book.yaml`. Seed re-init from the recorded set, add `init --refresh-rules`, and report stale versions (design R4). Verify the "Re-init after a library change", "Refresh to the library" and "Stale rules reported" scenarios with tests.

## 5. LLM rules, probes and line spans in the loop (spec: book-init)

- [x] 5.1 Extend the plan/review/patch answer schemas with `rules`, `probes` and `show`. Apply rule changes through validation and keep the previous valid `book.yaml` on failure. Verify the "Rule added in a patch" and "Invalid rule" scenarios with scripted-client tests.
- [x] 5.2 Implement lookup rounds (design R5): resolve probes against the whole body (40 matches, ±2 lines of context, a per-line timeout plus a whole-body time budget) and line spans (400 lines per round). Allow at most 2 rounds per step, not counted as iterations, with their usage added to the token report. Verify the "Missing headings located", "Probe with too many matches", "Span requested" and "Span over budget" scenarios, plus a timed-out probe returned as an error, with tests.
- [x] 5.3 Add the "rules and what they matched" excerpt section after the contents outline, and the hint for an override that loses matches against its built-in (design R6). Verify the "Rule matches shown" and "Override loses matches" scenarios with tests, including the REVIEW NEEDED verdict when the hint is unanswered.
- [x] 5.4 Update `system.md`, `plan.md`, `review.md` and `patch.md` (design R7): keep "use only line numbers you have seen", add probing for known text, and say when to prefer a rule over a single entry. Verify with a prompt-render test that each prompt mentions `probes`, `show` and `rules`, and that the system prompt still holds the line-number rule.
- [x] 5.5 Add the design notes to `openspec/changes/add-gutenberg-epub-pipeline/design.md` as a short pointer from D2 to this change. Verify that the pointer names `add-book-rules`.

## 6. Integration checks

- [x] 6.1 Run the "Numbered italic headings found" scenario end to end on `cthulhu-like` with a scripted client that probes `^\s*_\d+\. .+_\s*$`, adds a heading rule and patches. Verify three chapters at the heading lines with labels 1-3 and their titles, no open issue about missing chapters, and a READY verdict.
- [x] 6.2 Rewrite the failure-replay test from 1.3 to assert the fixed behaviour, and run the full verify gate (ruff, mypy, aislop, coverage). Verify that all of them pass.
- [x] 6.3 Re-run `uv run gutenpub make input/pg68283.txt` against the real model, and check that `books/the-call-of-cthulhu/book.yaml` has chapters at lines 60, 340 and 824 and records the rule that found them. This is a manual check, as the real book is not in the repository; verify by pasting the run's summary lines into the change notes.
  - Run of 2026-12-16 (claude-opus-5-5): `LLM loop: 2 iteration(s), stopped: converged`;
    `tokens: 9 call(s), 51831 input + 50519 cached + 14446 cache-write tokens, 11258 output tokens`;
    `3 chapter(s), 89 paragraph(s)`; `READY: reviewed by Claude, no issues left.`; epubcheck 0 errors.
    The plan step probed for the heading form and added `heading.italic_numbered`
    (`^\s*_(?P<num>\d{1,2})\.\s+(?P<title>[^_]+?)\.?_\s*$`, 3 matches); chapters at lines
    60, 340 and 824, each with `rule: heading.italic_numbered`. Before this change the same book
    stopped at the 5-iteration limit with chapters 2 and 3 missing (REVIEW NEEDED).

## Workflow follow-up

- Archive `add-gutenberg-epub-pipeline` before this change, since its specs are the base for the ADDED requirements here.
- Archive `add-book-rules` once the review requirements are met, and check that `openspec/specs/book-rules/spec.md` was created.
