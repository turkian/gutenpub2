# Spec Delta

## Purpose

Defines `book.yaml`, the per-book configuration that you can edit by hand. It is the only
place where a book's structure, removals, typography and cover choices are recorded, and
the only artifact the LLM may change.

## ADDED Requirements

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
