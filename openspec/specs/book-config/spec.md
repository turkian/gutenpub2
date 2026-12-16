# book-config Specification

## Purpose

Defines `book.yaml`, the per-book configuration that you can edit by hand. It is the only
place where a book's structure, removals, typography and cover choices are recorded, and
the only artifact the LLM may change.

## Requirements

### Requirement: Published schema
The system SHALL define the `book.yaml` format with a machine-readable schema and SHALL
reject any `book.yaml` that does not conform, reporting every violation with its path.

#### Scenario: Invalid field type
- **WHEN** `book.yaml` sets `structure.works` to a string
- **THEN** loading fails with an error that names `structure.works` and the expected type

#### Scenario: Schema export
- **WHEN** the user runs the schema export command
- **THEN** the system prints the JSON Schema of `book.yaml`

### Requirement: Tree structure with optional levels
The structure SHALL be a tree of works, parts and chapters, plus front and back matter.
Any level MAY be omitted, and the system SHALL fill in an implicit single work and no
parts when they are absent.

#### Scenario: Flat novel
- **WHEN** `book.yaml` lists only chapters
- **THEN** the loaded book has one implicit untitled work with no parts, containing those chapters in order

#### Scenario: Novel with parts
- **WHEN** `book.yaml` lists parts, each with chapters
- **THEN** the loaded book has one implicit work containing those parts and chapters in order

### Requirement: Line-anchored nodes
Every structure node and every removal SHALL refer to line numbers of the normalised
source text. Nodes SHALL be in increasing line order and SHALL NOT overlap.

#### Scenario: Out-of-order chapters
- **WHEN** chapter 3 starts on a line before chapter 2
- **THEN** validation fails, naming both chapters and their lines

#### Scenario: Line beyond source
- **WHEN** a node refers to a line number greater than the number of lines in the source
- **THEN** validation fails, naming the node

### Requirement: Source hash binding
`book.yaml` SHALL record a hash of its source text, and loading SHALL fail if the current
source text does not match that hash.

#### Scenario: Source edited after init
- **WHEN** `book.txt` was modified after `book.yaml` was written
- **THEN** loading fails with a message telling the user to run `init` again

### Requirement: Removals carry a reason
Every removal in `book.yaml` SHALL include a non-empty `reason`.

#### Scenario: Removal without reason
- **WHEN** a removal entry has no `reason`
- **THEN** validation fails, naming the entry

### Requirement: Safe regex patterns
Regex patterns in `book.yaml` SHALL be limited in length, SHALL compile, SHALL run under
a match timeout, and SHALL each match at least one line of the book body.

#### Scenario: Pattern does not compile
- **WHEN** a heading pattern is `CHAPTER (`
- **THEN** validation fails, naming the pattern and the compile error

#### Scenario: Pattern matches nothing
- **WHEN** a drop pattern matches no line of the body
- **THEN** validation fails, naming the pattern as unused

#### Scenario: Pattern too slow
- **WHEN** a pattern exceeds the match timeout on any line
- **THEN** validation fails, naming the pattern and the line

### Requirement: Book metadata
`book.yaml` SHALL hold the title, author, language (BCP 47) and, when known, the
Gutenberg ebook number. Title, author and language SHALL be required.

#### Scenario: Missing language
- **WHEN** `book.yaml` has no `meta.language`
- **THEN** validation fails, naming `meta.language`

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
