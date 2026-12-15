# Typography profiles

Typography runs **after** the visible-text check. The check makes sure that cleanup lost
or changed no visible character. Spacing rules then add or replace only whitespace, and
character changes (quotes, dashes) are listed per profile below. The colophon of every
book lists them too.

The profile comes from `meta.language` (`fr…` → `fr`, anything else → `en`). You can
force it with `typography.profile` in `book.yaml`.

All profiles:
- join hard-wrapped lines into paragraphs and collapse runs of spaces into one (the
  Gutenberg habit of two spaces after a full stop disappears);
- turn `_text_` into italics.

`preformatted` blocks (a cipher, a table) are left exactly as in the source: no spacing,
quote, dash or italics changes.

## `en`

Character changes:
- `--` becomes an em dash `—`;
- straight double quotes become curly quotes `“ ”` (opening after a space, an
  opening bracket or a dash, closing otherwise);
- straight single quotes and apostrophes become `‘ ’`.

Quotes that are already curly, as in many recent Gutenberg files, are left alone.

## `fr`

Spacing (no visible character changes):

| Where | Space | Example |
|---|---|---|
| inside guillemets | no-break space U+00A0 | `« Bon »` |
| before `;` `!` `?` | narrow no-break space U+202F | `Lidenbrock !` |
| before `:` | no-break space U+00A0 | `retentissantes :` |
| after a dialogue dash at the start of a paragraph | no-break space U+00A0 | `— Oui, Marthe` |

These follow the usual French rules (Imprimerie nationale): a full-width no-break space
before the colon and a narrow one before `;`, `!` and `?`. The rules leave alone times
(`2:30`), web addresses (`http://`) and a second mark in `!?`. Running the rules twice
changes nothing.

Character changes:
- `--` becomes an em dash `—`;
- straight apostrophes become typographic apostrophes `’` (`s’il`, `l’une`).
