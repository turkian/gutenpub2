# book-rules Specification

## Purpose

Lets each book carry its own line-matching rules for headings, removals and blocks, so `init`
can adapt to formatting the built-in rules do not know, and record the result so it can be
reproduced.

## Requirements

### Requirement: Named rule library
Every built-in line pattern used to find headings, removals or blocks SHALL be a rule with a
stable id, a kind (`heading`, `drop` or `block`), and a pattern matched against whole lines.
The library SHALL carry a rules version that changes whenever a built-in rule changes.

#### Scenario: Built-in rule listed by id
- **WHEN** the rule library is listed
- **THEN** it includes `heading.chapter_word`, `heading.part_word`, `heading.roman_alone` and `heading.number_alone`, each with its kind and pattern

#### Scenario: Version bumped on change
- **WHEN** the pattern of a built-in rule is changed
- **THEN** the library's rules version is different from the previous release

### Requirement: Rules match lines and never rewrite text
A rule SHALL only select source lines, for a heading, a removal or a block. A rule SHALL NOT
change the text of any line it matches.

#### Scenario: Heading rule on marked-up line
- **WHEN** a heading rule matches `_2. The Tale of Inspector Legrasse._` at line 340
- **THEN** line 340 becomes a chapter heading, and the visible-text check is unaffected by the rule

### Requirement: Book rules override or add
A book's rules SHALL merge with the library by id. A book rule with the id of a built-in rule
SHALL replace it, and a book rule with a new id SHALL be added. Every override and addition
SHALL carry a non-empty reason.

#### Scenario: Override a built-in rule
- **WHEN** `book.yaml` has a rule `heading.number_alone` with origin `override` and the pattern `^\s*_?(?P<num>\d{1,3})\.\s+(?P<title>.+?)_?\s*$`
- **THEN** heading candidates of kind number come from that pattern and not from the built-in one

#### Scenario: Add a rule without a reason
- **WHEN** a rule with origin `added` has no reason
- **THEN** validation fails, naming the rule

### Requirement: Heading rules expose number and title
A heading rule SHALL capture the heading's number (`num`) and MAY capture its title
(`title`). Candidates from different heading rules of the same level SHALL be able to form
one counting sequence.

#### Scenario: Mixed heading forms in one book
- **WHEN** chapter 2 is written `2. A chapter` and chapter 3 is written `__Chapter 3__`, and one rule matches each form
- **THEN** both lines are chapters 2 and 3 of the same sequence, in order

#### Scenario: Heading rule without a number group
- **WHEN** a heading rule has no `num` group
- **THEN** validation fails, naming the rule

### Requirement: Rule matches become line-anchored entries
In `init`, the matches of the effective rule set SHALL be turned into structure nodes,
removals and blocks with line numbers. Each entry SHALL name the rule that produced it.
`build` SHALL NOT run rules.

#### Scenario: Chapters materialised from a rule
- **WHEN** a heading rule matches lines 60, 340 and 824 with numbers 1, 2 and 3
- **THEN** `structure.chapters` holds three nodes at lines 60, 340 and 824, each with `rule` set to that rule's id

#### Scenario: Build ignores rules
- **WHEN** a rule's pattern is edited in `book.yaml` and `build` is run without `init`
- **THEN** the EPUB is built from the recorded line numbers, unchanged

### Requirement: Recorded rule set prevents drift
`init` SHALL record the book's full effective rule set and the library's rules version in
`book.yaml`. When `init` runs again on a book with a recorded rule set, it SHALL use the
recorded rules rather than the library, unless a refresh is asked for.

#### Scenario: Re-init after a library change
- **WHEN** the library changes `heading.roman_alone` and `init` runs again on a book whose `book.yaml` records the previous version of that rule
- **THEN** the recorded pattern is used and the chapters are unchanged

#### Scenario: Refresh to the library
- **WHEN** `init` runs with the refresh option on that book
- **THEN** built-in rules take the library's current patterns, overrides and added rules are kept, and the new rules version is recorded

#### Scenario: Stale rules reported
- **WHEN** a book's recorded rules version is older than the library's
- **THEN** `init` reports that the book's rules are older than the library
