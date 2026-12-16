Fix these issues by editing book.yaml. Change only what the issues require; keep every
other part of the file as it is.

Issues:
{{issues}}

Current book.yaml:
```yaml
{{config}}
```

Excerpts of book.txt around the issues, with line numbers:
{{excerpts}}

When an issue asks for a `blocks` entry, check the kind against the excerpt: `quote` when the
source lines run to the wrap width (verse wrapped like prose: two verse lines on one source
line, breaks in mid-phrase), `verse` or `letter` only when each source line is one line of the
original. If an issue asks for a kind the excerpt contradicts, keep the right kind and say why
in `notes`, quoting the lines.

A deterministic check can be wrong for a particular book (for example, it misread the plain-text
contents list). If you are sure a `[warning]` from a deterministic check is wrong, do not change
book.yaml to silence it: list it in `dismissed` with its `code`, its `line` (0 if none) and the
reason, which is shown to the reader of book.yaml. Errors, `review` findings and `package`
faults cannot be dismissed. Leave `dismissed` empty otherwise.

When an issue names headings, lines or text the excerpts do not show, look them up (`probes`,
`show`) before you answer: do not leave the issue open for lack of a line number. When several
headings share a form no rule catches, add or override a rule (see `rules`) rather than listing
each heading; the rule's matches are added for you, and the next review sees them.

Return the complete corrected book.yaml in `book_yaml`, and in `notes` one line per change.
If a question stays open even after your lookups, say so in `notes` with the source lines it
concerns: the next review is shown those lines and answers it.
