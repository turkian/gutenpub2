# Design

## Context

The repository is empty apart from `docs/ebook-preparation-guide.md`, the lessons from
the Strobist blog-to-EPUB pipeline. Its principles apply here as they stand: never edit
the source, keep normalising separate from removing, account for everything, and
validate on every build. Motivation and scope are in proposal.md.

Gutenberg `.txt` input observed in the samples (`../gutenpub/books/`):
- Optional UTF-8 BOM, CRLF line endings, lines hard-wrapped at about 70 columns, and a
  blank line between paragraphs.
- A header (`Title:`, `Author:`, `Release date: … [eBook #N]`, `Language:`), the body
  between `*** START OF …` and `*** END OF …`, and a long licence after it.
- The structure is only implied by layout: `CHAPTER I. Title`, a roman numeral alone on a
  line (`I`), a plain-text table of contents that repeats the headings, and
  `[Illustration: …]` placeholders.
- `_italics_` written with underscores, and French dialogue with `«  »`, `—` and double
  spaces before `!` and `?`.

## Goals / Non-Goals

**Goals:**
- `build` is pure: the same `book.txt` + `book.yaml` + cache produce byte-identical HTML
  (the EPUB differs only in its build date).
- The LLM is an optional advisor inside `init`. `build` never calls it, and `init`
  without an API key still writes a usable heuristic-only `book.yaml`.
- Every decision that affects the book can be read and edited in `book.yaml`.

**Non-Goals:**
- Getting the structure right with heuristics alone on hard books. The loop and your
  review cover the rest.
- Running in parallel, or processing many books in one batch (one book per command).

## Decisions

### D1. Two commands and one config file, the network used only in `init`
`init` = analyse + loop + cover search, and it writes `books/<slug>/`. `build` = offline
and deterministic. This follows the guide's "download once, build offline" rule.
*Alternative:* one command that does everything. Rejected: builds would not be
repeatable, the LLM would be called on every build, and there would be nowhere for you
to review the result.

### D2. The LLM edits `book.yaml` only, with regexes as data (option "A+")
Cleanup behaviour lives in a tested Python rule library. The LLM picks rules and sets
their parameters, lists line ranges for structure and removals, and may supply regex
patterns as strings. It never writes code.
*Alternatives:* (A) config without regexes, too rigid for odd headings; (B) LLM-written
cleanup code, which can't be reproduced or tested, and running generated code is risky.
When the loop keeps failing on a kind of book, you add a new rule to the library, with
its keep and drop tests.

### D3. Treat `book.yaml` as untrusted input, checked against a schema
A typed model (Pydantic) defines the schema and exports it as JSON Schema, which is the
contract handed to the LLM. Every LLM patch is parsed and validated. A failure becomes
one more issue fed back to the loop, never a crash. Regex safety: a maximum pattern
length, compilation with the `regex` module and a match timeout, and every pattern must
match at least one line of the body.

### D4. Tree structure with implicit levels
`book > works[] > parts[] > chapters[]`, plus `front[]` and `back[]`. Any level can be
left out. The loader fills in one unnamed work, and no parts when none are given. An
implicit level produces no divider page and no menu entry. The EPUB nav is built from
the tree in reading order, which satisfies epubcheck NAV-011 by construction.
*Alternative:* a flat chapter list now, made into a tree later. Rejected: every saved
`book.yaml` would need migrating.

### D5. Structure is anchored to line numbers in the source text
Every node and removal points to **line numbers in the normalised source** (BOM removed,
LF endings). This is the "line space". Heuristics produce candidates in line space, the
LLM answers in line space, and `build` slices the text in line space. `book.yaml` stores
a hash of the source so that a changed `book.txt` is detected and refused.
*Alternative:* anchors based on the text content. More robust to edits, but the source
never changes (rule 1), so line numbers are simpler and exact.

### D6. Processing order in `build`
```
read + hash check -> body bounds -> removals (with reasons) -> structure split
  -> per chapter: unwrap paragraphs -> inline markup (_x_ -> <i>) -> special blocks
     (verse/letters: keep lines) -> typography profile -> blocks
  -> visible-text check (normalising steps only) -> HTML -> EPUB -> epubcheck
```
The visible-text check compares the text with **all whitespace removed and markup
markers removed** (`_` used for italics) before and after normalising. Unwrapping lines
and adding typographic spaces leave it unchanged. Typographic replacements that do change
characters (straight quotes to curly quotes, `--` to an em dash) are applied
**after** the check and are listed in the typography profile.

### D7. The `init` loop
```
analyse (no LLM): header facts, line-length stats, heading candidates, TOC block,
                  quote style, italics count, illustration markers, odd blocks
plan    (LLM):    facts + head/tail excerpts + candidates -> book.yaml v1
loop i=1..5:
  run heuristics with book.yaml vi
  gates (no LLM; all must pass): schema valid, visible-text check, chapters in order and
         matching the detected TOC, paragraph-length outliers under threshold,
         epubcheck 0 errors
  review (LLM): targeted excerpts only (each chapter start, removed blocks, longest and
                shortest paragraphs, borderline candidates) -> issues[]
  stop if no gate failures and no issues | same issues twice | i == 5
  patch  (LLM): issues -> new book.yaml v(i+1) (whole file, re-validated)
```
Each iteration writes `books/<slug>/.init/iter-NN/` (book.yaml, gate report, issues, LLM
token usage). The final `book.yaml` is copied to `books/<slug>/book.yaml` with a header
comment summarising the run and any remaining issues.
*Why excerpts and not the whole book:* a 10k-line novel is about 100k tokens per call.
The heuristics already know where the risk lies.

### D8. LLM integration
Anthropic SDK, with the key from `ANTHROPIC_API_KEY`. The model is set by the
`GUTENPUB_MODEL` environment variable or a CLI flag. The default is the latest capable
Claude model, chosen when this is implemented. Structured output: the LLM returns the
whole `book.yaml` as YAML, which is then validated (D3). Prompts live as versioned files
in the package, so changes to them show up in the history. Without an API key, `init`
stops after `analyse` and writes the heuristic draft, with a warning.

### D9. Cover
`init` searches Wikimedia Commons (title, author, and illustrator if one is detected)
and then a CC0 museum API. Only files with a licence it can read and accept (public
domain, CC0, CC BY, CC BY-SA) are kept. It caches 3 to 5 candidates in `cache/cover/`
with a `credits.yaml` (author, title, licence, source URL), and the LLM picks one
(without an LLM, the first). `build` composes a 1600×2560 cover with Pillow, as in the
guide: it trims borders, puts the image in the top ~64% and the title in a band
underneath, and uses a full-page SVG cover page with its own CSS. With no candidate, or
with `cover: text-only`, it makes a typographic cover. The exact APIs are confirmed by a
spike before the cover code is written.

### D10. Stack and layout
Python with uv; `typer` for the CLI; Pydantic; `regex`; PyYAML (`ruamel.yaml` if keeping
comments turns out to matter); Pillow; ebooklib, with every page declared as
`application/xhtml+xml` (guide, OPF-043); `httpx`; pytest; epubcheck through `make check`.
```
src/gutenpub/{cli, config, analyse, rules/, typography/, structure, html, epub, cover, llm/}
books/<slug>/{book.txt, book.yaml, cache/, .init/}   committed
build/<slug>/{html/, <slug>.epub}                    ignored
tests/ (fixtures cut from the sample books)
```

## Risks / Trade-offs

- [The LLM loop does not settle, for example by flipping a chapter in and out] → a
  "same issues twice" stop, a maximum of 5 iterations, and the full history kept in
  `.init/` so you can see what happened.
- [The LLM review accepts a bad result] → the deterministic gates come first and must
  pass. Your review of `book.yaml` is always the final step.
- [A regex in `book.yaml` hangs the build] → length cap, match timeout, and a
  "must match" check (D3).
- [Line-number anchors break if `book.txt` is edited] → the source hash check refuses to
  build and asks you to run `init` again.
- [A cover's licence is misread] → only machine-readable licences on the allow-list are
  accepted. The credit is required, and `build` stops if it is missing.
- [LLM cost per book] → excerpts only. Each run logs its token usage, and the iteration
  cap bounds the cost.
- [Heuristics tuned on 5 samples overfit] → test fixtures from each sample, plus keep
  tests for every drop rule (guide §7). Anthologies are explicitly not tuned.

## Open Questions

- Which CC0 museum API to use as the second cover source (Art Institute of Chicago, Met,
  or Rijksmuseum). The spike decides.
- The exact thresholds for paragraph-length outliers. They will be tuned against the
  sample books.
