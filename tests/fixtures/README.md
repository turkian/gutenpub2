# Test fixtures

- `books/`: the five sample Gutenberg books, raw as downloaded (UTF-8 BOM, CRLF).
- `mini/`: small books cut from the raw bytes of the samples (BOM and CRLF kept),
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
