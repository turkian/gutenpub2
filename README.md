# gutenpub

Turn a Project Gutenberg plain-text file (`.txt`) into a clean, validated EPUB 3 that reads
like a printed book.

- Credits Project Gutenberg and its volunteers on the page after the cover, and keeps the full
  Project Gutenberg licence at the end of the book.
- Removes repeated title pages, plain-text tables of
  contents and production notes, and lists every removal in the book's colophon.
- Rebuilds paragraphs, chapters and parts, keeps verse and other line-sensitive text as it is,
  turns `_text_` into italics, and applies English or French typography (curly quotes, dashes,
  French spacing).
- Finds an open-licence cover image (Wikimedia Commons, then the Met) and credits it.
- Lays the book out with book typography: indented, justified paragraphs, chapter openings with
  a small-caps lead-in, title and contents pages, and accessibility metadata.
- Validates every EPUB with EPUBCheck.

Claude (through the Anthropic API) refines the configuration and picks the cover. Without
credentials, everything still works from heuristics alone.

## Install

You need [uv](https://docs.astral.sh/uv/) and EPUBCheck: Java with an EPUBCheck jar, or an
`epubcheck` command on PATH (Homebrew, Debian and pip all install one).

```sh
uv sync
pip install --user epubcheck          # provides the EPUBCheck jar; or set EPUBCHECK_JAR=/path/to/epubcheck.jar
```

For the Claude steps, sign in once with the Anthropic CLI (`ant auth login`), or put a key in
`.env` (copy `.env.example` to `.env`; it is git-ignored):

```sh
cp .env.example .env                  # then set ANTHROPIC_API_KEY=...
```

## Get a book

On a book's page at [gutenberg.org](https://www.gutenberg.org/), download **Plain Text UTF-8**
(for *The Gods of Mars*, <https://www.gutenberg.org/ebooks/64>, file `pg64.txt`). To try
gutenpub first, four short simulated books come with the tests in `tests/fixtures/books/`. This runs
without credentials or network:

```sh
uv run gutenpub make tests/fixtures/books/the-quiet-orchard.txt --no-llm --no-cover
```

## One step: `.txt` to EPUB

```sh
uv run gutenpub make path/to/pg64.txt     # or: make book SRC=path/to/pg64.txt
```

This drafts `books/<slug>/book.yaml` (heuristics, the Claude refinement loop, cover search)
and then builds `build/<slug>/<slug>.epub`.
If `book.yaml` already exists, it is kept and only the build runs; `--force` drafts it again.

Every run ends with a verdict, also written at the top of `book.yaml`: `READY`, `REVIEW NEEDED`
(open questions are listed in `book.yaml`), `NOT REVIEWED` (heuristics only) or `NOT READY`
(exit status 3). See [docs/llm-loop.md](docs/llm-loop.md#verdict).

## Step by step

```sh
uv run gutenpub init path/to/pg64.txt     # draft books/the-gods-of-mars/book.yaml (network)
# review and edit books/the-gods-of-mars/book.yaml
uv run gutenpub build the-gods-of-mars    # offline: EPUB + EPUBCheck
```

Useful options: `--no-llm` (heuristics only), `--no-cover` (text-only cover, no network),
`--max-iterations N`, `--model`, `--no-check` (skip EPUBCheck). `gutenpub cover <slug>` searches
and chooses the cover again without touching the rest of `book.yaml`. `gutenpub schema` prints
the JSON Schema of `book.yaml`.

The Makefile wraps the same commands:

| Target | Runs |
|---|---|
| `make book SRC=path/to/pg64.txt` | `gutenpub make` |
| `make init SRC=path/to/pg64.txt` | `gutenpub init` |
| `make build BOOK=<slug>` | `gutenpub build` |
| `make check BOOK=<slug>` | EPUBCheck on the built EPUB |
| `make test` | the test suite |
| `make clean` | removes `build/` |

Extra options go in `MAKE_ARGS`, `INIT_ARGS` or `BUILD_ARGS`, for example
`make book SRC=pg64.txt MAKE_ARGS=--no-llm`.

## Where things live

```
books/<slug>/book.txt          the source text, as downloaded
books/<slug>/book.yaml         what to keep, drop and how to structure it (edit this)
books/<slug>/cache/cover/      cover candidates and credits.yaml
books/<slug>/.init/            history of the Claude refinement loop
                               (books/ and build/ are git-ignored)
build/<slug>/<slug>.epub       the book
```

## Settings

| Variable | Default | Use |
|---|---|---|
| `ANTHROPIC_API_KEY` | | Claude credentials (or `ant auth login`) |
| `GUTENPUB_CONTACT` | | a URL or email for the cover search User-Agent; Wikimedia Commons is skipped without it |
| `GUTENPUB_MODEL` | `claude-opus-5-5` | Claude model |
| `GUTENPUB_EFFORT` | `high` | Claude effort (`low` to `max`) |
| `EPUBCHECK_JAR` | found automatically | path to `epubcheck.jar` |
| `SOURCE_DATE_EPOCH` | now | fixed build date for reproducible EPUBs |

## Documentation

- [docs/book-yaml.md](docs/book-yaml.md): the `book.yaml` format, including covers.
- [docs/llm-loop.md](docs/llm-loop.md): how the Claude loop works, its costs and history.
- [docs/typography.md](docs/typography.md): the English and French typography rules.

## Development

```sh
make test        # or: uv run pytest -q
make verify      # every check below, in order; run it before a commit
make fix         # apply ruff's formatting and safe lint fixes
```

`make verify` runs:

| Target | Check |
|---|---|
| `make format-check` | `ruff format --check`: the code is formatted |
| `make lint` | `ruff check`, with the rule set in `pyproject.toml` |
| `make typecheck` | `mypy --strict` on `src/`, with the pydantic plugin |
| `make slop` | [aislop](https://scanaislop.com) quality gate: function and file size, nesting, parameters, leftover AI patterns; fails below a score of 90 (`.aislop/config.yml`) |
| `make coverage` | the tests, failing under 90 % branch coverage |

aislop is a Node.js tool: it needs Node.js 20 or later. The `aislop` package in the dev
dependencies pins its version and runs it through `npx`. `make slop` turns its telemetry and
history off, and its dependency audit is disabled, so the check runs offline. A finding that
is intended is silenced on its line with `# aislop-ignore-next-line <rule> -- <reason>`.

Tests never touch the network or the API: HTTP answers are recorded and Claude is scripted.

### Secrets

A pre-push hook ([.githooks/pre-push](.githooks/pre-push)) scans the commits of each push with
[gitleaks](https://github.com/gitleaks/gitleaks) and refuses the push if it finds an API key,
token or private key. Install gitleaks (e.g. `brew install gitleaks`), then enable the hook once
per clone:

```sh
make hooks       # git config core.hooksPath .githooks
make secrets     # scan the whole history, e.g. before making the repository public
```

Without gitleaks the push is refused with an install hint; `git push --no-verify` skips the
check once. A false positive is silenced with a `gitleaks:allow` comment on its line, or its
fingerprint in `.gitleaksignore`. Keys belong in `.env`, which is git-ignored.

## Licence

The code is under the [MIT licence](LICENSE). The books you convert keep their own terms: a
Project Gutenberg text comes with the Project Gutenberg License, which gutenpub keeps at the end
of every EPUB it builds.
