# Test fixtures

- `books/`: six simulated Project Gutenberg books, a few pages each. Their stories, authors and
  ebook numbers (90001-90006) are invented; their layout copies real Gutenberg files (header,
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
  - `the-idol-in-the-clay.txt` (short story, eBook 90005): the *Call of Cthulhu* regression
    (PG 68283). Its three headings are the real ones, `_1. The Horror in Clay._`,
    `_2. The Tale of Inspector Legrasse._` and `_3. The Madness from the Sea._`, laid out as in
    that file: centred, four blank lines above, one blank line below the first and two below
    the others. The prose is invented, and long enough that headings 2 and 3 fall outside the
    60-line "start of the body" excerpt. No built-in heading rule matches them.
  - `the-three-lamps.txt` (short story, eBook 90006): chapters written in two forms in one
    book, `1. The Lighthouse` / `2. a chapter of rain` and `__Chapter 3__` / `__Chapter 4__`.
    No built-in heading rule matches them.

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
