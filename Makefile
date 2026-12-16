# Gutenberg .txt -> EPUB 3.
#
#   make book SRC=path/to/book.txt   one step: draft (LLM, cover search) if needed, then build + epubcheck
#   make init SRC=path/to/book.txt   draft books/<slug>/book.yaml (network, LLM)
#   make build BOOK=<slug>           EPUB, offline
#   make check BOOK=<slug>           epubcheck on build/<slug>/<slug>.epub
#   make test                        run the test suite
#   make verify                      every check below, as CI would run them (fastest first)
#     make format-check / lint       ruff formatting and lint
#     make typecheck                 mypy --strict on src/
#     make slop                      aislop: AI-slop patterns, size limits, duplicates (needs Node >= 20)
#     make coverage                  tests with a branch-coverage floor
#   make fix                         apply ruff formatting and safe lint fixes
#   make hooks                       enable the pre-push secret check (gitleaks) in this clone
#   make secrets                     scan the whole git history for secrets (gitleaks)
#   make clean                       remove build/
#
# Pass options through, e.g. make init SRC=x.txt INIT_ARGS="--force", make book SRC=x.txt MAKE_ARGS="--force"

UV         ?= uv
GUTENPUB   := $(UV) run gutenpub
EPUBCHECK  ?= epubcheck
BOOK       ?=
SRC        ?=
INIT_ARGS  ?=
BUILD_ARGS ?=
MAKE_ARGS  ?=

.PHONY: book init build check test clean verify format-check lint typecheck slop coverage fix hooks secrets

book:
	@test -n "$(SRC)" || (echo "usage: make book SRC=path/to/book.txt" && exit 2)
	$(GUTENPUB) make "$(SRC)" $(MAKE_ARGS)

init:
	@test -n "$(SRC)" || (echo "usage: make init SRC=path/to/book.txt" && exit 2)
	$(GUTENPUB) init "$(SRC)" $(INIT_ARGS)

build:
	@test -n "$(BOOK)" || (echo "usage: make build BOOK=<slug>" && exit 2)
	$(GUTENPUB) build "$(BOOK)" $(BUILD_ARGS)

check:
	@test -n "$(BOOK)" || (echo "usage: make check BOOK=<slug>" && exit 2)
	$(EPUBCHECK) "build/$(BOOK)/$(BOOK).epub"

test:
	$(UV) run pytest -q

# aislop writes no history and sends no telemetry from here (also set in .aislop/config.yml).
AISLOP := AISLOP_NO_TELEMETRY=1 AISLOP_NO_HISTORY=1 $(UV) run aislop

verify: format-check lint typecheck slop coverage

format-check:
	$(UV) run ruff format --check src tests

lint:
	$(UV) run ruff check src tests

typecheck:
	$(UV) run mypy

slop:
	$(AISLOP) ci --human

coverage:
	$(UV) run pytest -q --cov --cov-report=term

fix:
	$(UV) run ruff format src tests
	$(UV) run ruff check --fix src tests

# Secrets: the pre-push hook scans each push with gitleaks (https://github.com/gitleaks/gitleaks).
hooks:
	git config core.hooksPath .githooks
	@echo "pre-push secret check enabled (needs gitleaks on PATH)"

secrets:
	gitleaks git --no-banner --redact -v .

clean:
	rm -rf build/
