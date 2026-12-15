Choose the best cover for "{{title}}" by {{author}} among these candidate images, shown in
the same order:

{{candidates}}

A good cover is clearly linked to this book: its original cover art or illustrations first;
otherwise an artwork that plainly shows the book's subject or setting (not just a shared word
in its title). It reads well as a small thumbnail and is not a page of text, a diagram or a
library stamp. A clean typographic cover is better than a loosely related picture: when in
doubt, answer 0.

- `choice`: the candidate number, or 0 if none is good enough (a typographic cover is then used).
- `crop`: when the chosen image is a scan of a whole book page, the box around the illustration
  only, as fractions of the width and height [left, top, right, bottom], leaving out the running
  head, body text, caption, page edges and stamps. Use [] to keep the whole image.
- `title_in_image`: true when the chosen artwork itself shows the book's title (lettering on a
  cover painting or jacket), so no title band is added below it.
- `reason`: one short sentence.
