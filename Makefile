# Gutenberg .txt -> EPUB 3.
#
#   make book SRC=path/to/book.txt   one step: draft (LLM, cover search) if needed, then build + epubcheck
#   make init SRC=path/to/book.txt   draft books/<slug>/book.yaml (network, LLM)
#   make build BOOK=<slug>           HTML preview + EPUB, offline
#   make check BOOK=<slug>           epubcheck on build/<slug>/<slug>.epub
#   make test                        run the test suite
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

.PHONY: book init build check test clean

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

clean:
	rm -rf build/
