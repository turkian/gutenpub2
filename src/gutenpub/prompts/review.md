Review the result of applying this book.yaml. The deterministic checks already ran; their
findings are listed below. Look at the excerpts of the cleaned book and report only real
problems a reader would notice: a heading missed or wrongly detected, a chapter title wrong,
book text removed that should stay, non-book material (credits, table of contents, notes,
advertisements) left in, verse or a letter run together into one paragraph.

Check the contents first (the first excerpt): it must read in the book's order, with no
chapter number going back or repeating within one list, no story or section missing, and
nothing listed that is not a heading. A magazine issue, an anthology or a collection must be
grouped under `structure.works`, one work per story with its title and author.

Then check that the book is complete and well made, as a careful ebook editor would:

- Complete: every chapter, story, preface, appendix and note of the original is there, in
  order, and none is cut short or empty. Compare the numbers below with the source: a chapter
  far longer than the others usually hides a missed heading; one with a few words is often a
  false heading.
- Clean: none of the Project Gutenberg header, licence, credits or file notes is left in the
  book; a transcriber's note stays only if it helps the reader. Scanned page numbers,
  illustration markers and running heads are gone.
- Structured: each heading is one heading (label and title together, `heading_lines`), front
  matter (dedication, preface, foreword) and back matter (appendix, notes, glossary, endnotes,
  advertisements) are placed as such, not as chapters; scene breaks are breaks, not stray
  ornaments or rows of asterisks in the text; verse, letters and tables keep their lines.
- Described: the title, subtitle, author, language and illustrator in `meta` match the
  title page of the source.

Faults in the EPUB package itself (code `package`) are gutenpub bugs; do not report them
again and do not try to work around them in book.yaml.

Do not report style preferences or things that are correct. If everything is fine, return
an empty `issues` list.

Current book.yaml:
```yaml
{{config}}
```

Findings of the deterministic checks:
{{gates}}

The built book in numbers, with hints from the audit for you to judge (a hint is a
suspicion, not a fault: report it only if the excerpts confirm it):
{{audit}}

Excerpts (source line numbers on the left; `->` marks what the pipeline made of it):
{{excerpts}}

For each issue give the source `line` it concerns (0 if none), the `problem`, and the
`fix` in book.yaml terms.
