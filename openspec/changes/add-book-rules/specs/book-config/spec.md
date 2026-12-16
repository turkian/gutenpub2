# Spec Delta

## ADDED Requirements

### Requirement: Rules section
`book.yaml` SHALL accept an optional `rules` section: a rules version and a list of rules.
Each rule has an `id`, a `kind`, an `origin` (`builtin`, `override` or `added`), a `pattern`,
a `reason` (required unless the origin is `builtin`) and a `matches` count. Without a `rules`
section, the library's rules apply.

#### Scenario: Existing book.yaml without rules
- **WHEN** a `book.yaml` written before this change, with no `rules` section, is validated and built
- **THEN** validation passes and the build output is unchanged

#### Scenario: Unknown origin
- **WHEN** a rule has origin `custom`
- **THEN** validation fails, naming the rule and the allowed origins

### Requirement: Rule patterns are safe
Every rule pattern SHALL compile and run under the same match timeout as other patterns in
`book.yaml`. `override` and `added` rules SHALL also meet the same length limit, and SHALL match
at least one line of the body. A `builtin` rule MAY match none, and is not held to the length
limit, because the library wrote it.

#### Scenario: Unused built-in rule
- **WHEN** the recorded rule `heading.part_word` has origin `builtin` and matches no line
- **THEN** validation passes and the rule is recorded with `matches: 0`

#### Scenario: Long built-in rule
- **WHEN** the recorded rule `heading.chapter_word` has origin `builtin` and a pattern longer than the length limit
- **THEN** validation passes

#### Scenario: Long added rule
- **WHEN** a rule with origin `added` has a pattern longer than the length limit
- **THEN** validation fails, naming the rule

#### Scenario: Unused added rule
- **WHEN** a rule with origin `added` matches no line of the body
- **THEN** validation fails, naming the rule as unused

#### Scenario: Slow rule pattern
- **WHEN** a rule pattern exceeds the match timeout on any line
- **THEN** validation fails, naming the rule and the line

### Requirement: Rule provenance on entries
Structure nodes, removals and blocks SHALL accept an optional `rule` field naming the rule
that produced them. A `rule` field SHALL name a rule in the `rules` section.

#### Scenario: Provenance names a missing rule
- **WHEN** a chapter node has `rule: heading.italic_number` and no rule has that id
- **THEN** validation fails, naming the node and the missing rule

#### Scenario: Hand-written entry
- **WHEN** a chapter node has no `rule` field
- **THEN** validation passes and the node is treated as written by hand or by the LLM
