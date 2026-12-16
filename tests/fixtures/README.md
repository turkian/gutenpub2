# Test fixtures

- `books/`: four simulated Project Gutenberg books, a few pages each. Their stories, authors and
  ebook numbers (90001-90004) are invented; their layout copies real Gutenberg files (header,
  START/END markers, a shortened licence with its `Section N.` headings), so the heuristics meet the
  same cases as on a full book. Each one carries a set of cases:
  - `the-lanterns-of-vell.txt` (English novel, UTF-8 BOM and CRLF): a plain-text contents list
    (`CHAPTER I. The Glass Harbour` …), a FOREWORD, `CHAPTER I` with its title on the next line,
    the title and `by Author` repeated, an indented song.
  - `le-phare-des-brumes.txt` (French novel): the library's thanks and an editor's note to drop,
    lone roman numerals `I` … `VI` without titles, `«  »` dialogue, and a chapter of one-line
    replies shouted through the fog (not a file with a blank line after every line).
  - `the-quiet-orchard.txt` (short story): no chapters, a `Credits:` header field, the credits,
    title and `By AUTHOR` lines to drop, two indented quotations of a letter.
  - `uncharted-worlds-1931-06.txt` (magazine issue): four stories found by their `By Author`
    lines (one without underscores), a serial whose second part resumes at Chapter VIII under a
    title and subtitle, a story with its own Chapter I, the readers' letters as back matter, a
    story paragraph that opens with “produced by” (not credits) and a `+----+` transcriber's box.

  Tests that need more than a few pages build it from these: `test_review_input_bounded` pads the
  French novel past 10,000 lines.
- `mini/`: small excerpts cut from the raw bytes of two real Gutenberg books (BOM and CRLF kept),
  each with its header, START/END markers and the start of the licence:
  - `gods-mini.txt`: header, plain-text TOC (`CHAPTER I. The Plant Men` …), FOREWORD,
    the openings of CHAPTER I and II (`CHAPTER I` + title on the next line), the
    `[Illustration] caption` paragraph, curly quotes.
  - `verne-mini.txt`: French header, editor's notes, lone roman numerals `I` / `II`,
    `«  »` and `—` dialogue with double spaces, `_Traité … transcendante_` across lines.

## http/

Recorded API answers for the cover search tests (no live network in tests).

- `commons-gods-of-mars.json`: the Wikimedia Commons answer to `"Gods of Mars" Burroughs`
  (2026-12-15), trimmed to four files. The frontispiece's size was raised to 852×1316 so that
  two candidates pass, and one file without a licence ("The Gods of Mars poster") was added for
  the unknown-licence scenario.
