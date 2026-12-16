# Spec Delta

## ADDED Requirements

### Requirement: The LLM may change rules
In the plan and patch steps, the LLM SHALL be able to override a rule by id or add a rule,
with a reason. The loop SHALL apply the new rule set, turn its matches into line-anchored
entries, and keep the previous valid `book.yaml` when the rule set fails validation.

#### Scenario: Rule added in a patch
- **WHEN** the patch step adds a heading rule matching `_N. Title._` lines
- **THEN** the next iteration's `book.yaml` records the rule and has chapter nodes at every line it matched, each naming the rule

#### Scenario: Invalid rule
- **WHEN** the patch step adds a rule whose pattern does not compile
- **THEN** the error is fed back as an issue and the previous valid `book.yaml` is kept

### Requirement: Rule-sourced entries follow their rule
When the rule set changes, entries produced by a rule SHALL be replaced by that rule's new
matches. Entries without a `rule` field SHALL be kept, unless a rule-sourced entry falls on
the same line.

#### Scenario: Override replaces its chapters
- **WHEN** chapters at lines 60 and 340 came from `heading.number_alone`, and an override of that rule now matches lines 60, 340 and 824
- **THEN** the structure has chapters at 60, 340 and 824, all naming the rule

#### Scenario: Hand-written node kept
- **WHEN** an epilogue section without a `rule` field is at line 1200 and the rule set changes
- **THEN** the epilogue is still at line 1200

### Requirement: Probes search the whole body
The LLM SHALL be able to send probes: patterns that the loop runs against the whole body. The
loop SHALL return each probe's match count and its first matches with their line numbers and
context, within a budget, in the same step.

#### Scenario: Missing headings located
- **WHEN** the review knows the text of a heading but no excerpt shows its line, and it sends the probe `^\s*_\d+\. .+_\s*$`
- **THEN** it receives every matching line with its number, so the heading can be anchored without guessing

#### Scenario: Probe with too many matches
- **WHEN** a probe matches 900 lines
- **THEN** the answer gives the count and only the first matches allowed by the budget

### Requirement: Line spans on request
The LLM SHALL be able to ask for specific source line spans it has not seen. The loop SHALL
return them in the same step, within a line budget, and report any span it cut short.

#### Scenario: Span requested
- **WHEN** the patch step asks for lines 330-350
- **THEN** it receives those lines with their numbers before it answers

#### Scenario: Span over budget
- **WHEN** the LLM asks for lines 1-5000
- **THEN** it receives the lines allowed by the budget and a note that the span was cut short

### Requirement: Review sees what each rule matched
The review SHALL be shown, for each `override` and `added` rule, its reason, match count and
the lines it matched. An override that matches fewer lines than the built-in rule it
replaces SHALL be raised as a hint that the review answers.

#### Scenario: Rule matches shown
- **WHEN** an added heading rule matches lines 60, 340 and 824
- **THEN** the review excerpts include those three lines under that rule's id

#### Scenario: Override loses matches
- **WHEN** an override of `heading.roman_alone` matches 3 lines where the built-in rule matched 24
- **THEN** the review receives a hint naming the rule and both counts, and an unanswered hint makes the verdict REVIEW NEEDED

### Requirement: Numbered italic headings found
With an LLM available, `init` SHALL find every chapter of a single work whose headings are
centred, italic, numbered lines (`_1. Title._`), whatever the blank lines around each
heading, even when the built-in rules match none of them.

#### Scenario: Call of Cthulhu regression
- **WHEN** `init` runs on a story with headings `_1. The Horror in Clay._`, `_2. The Tale of Inspector Legrasse._` and `_3. The Madness from the Sea._`, where only the first falls in the opening excerpt and the later ones have two blank lines below them
- **THEN** the final `book.yaml` has three chapters at those headings' lines, with labels 1, 2 and 3 and their titles, and no issue is left open about missing chapters
