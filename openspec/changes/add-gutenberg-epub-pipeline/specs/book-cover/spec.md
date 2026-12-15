# Spec Delta

## Purpose

Gives every book a cover made from an open-licence image with a verifiable credit,
or a text-only cover when no suitable image is found.

## ADDED Requirements

### Requirement: Candidate search during init
`init` SHALL search open image sources for 3 to 5 cover candidates related to the book
(title, author, illustrator), trying Wikimedia Commons first and then a CC0 museum
source.

#### Scenario: Candidates found
- **WHEN** `init` runs for "Voyage au centre de la Terre" by Jules Verne
- **THEN** between 3 and 5 candidate images are saved under `books/<slug>/cache/cover/`

### Requirement: Licence allow-list
Only images with a machine-readable licence of public domain, CC0, CC BY or CC BY-SA
SHALL be kept as candidates.

#### Scenario: Unknown licence rejected
- **WHEN** a search result has no machine-readable licence
- **THEN** it is not saved as a candidate

### Requirement: Credit recorded
Each candidate SHALL be stored with its author, title, licence and source URL, and the
chosen cover in `book.yaml` SHALL include these credits.

#### Scenario: Credit in config
- **WHEN** a candidate is chosen
- **THEN** `book.yaml` `cover` holds its file, author, licence and source URL

### Requirement: Cover choice
`init` SHALL choose one candidate (with LLM help when available, otherwise the first),
and the user SHALL be able to switch to another cached candidate or a local file by
editing `book.yaml`.

#### Scenario: Switch candidate
- **WHEN** the user changes `cover.file` to another cached candidate and updates its credit
- **THEN** the next build uses that image

### Requirement: Build requires credit for image covers
`build` SHALL refuse to use an image cover whose credit (author, licence or source) is
missing.

#### Scenario: Missing credit
- **WHEN** `cover.file` is set and `cover.licence` is empty
- **THEN** `build` stops with an error naming the missing field

### Requirement: Cover composition
`build` SHALL compose a portrait cover of 1600×2560 pixels from the chosen image and the
book's title and author, removing thin uniform borders from the image and never
upscaling it beyond its own resolution.

#### Scenario: Composed cover
- **WHEN** a book with an image cover is built
- **THEN** the EPUB cover image is 1600×2560 and shows the image with the title and author

### Requirement: Text-only fallback
When no candidate exists or `book.yaml` sets the cover to text-only, `build` SHALL
generate a typographic cover with the title and author and SHALL print a note saying so.

#### Scenario: No candidates
- **WHEN** the search found no acceptable image
- **THEN** the build produces a text-only cover and the report says the cover is text-only
