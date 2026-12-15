# Guide: turning source text into a clean ebook

Distilled from building `Strobist.epub` (273 blog posts and 1,158 photos, packaged as a
5-part EPUB 3 that passes epubcheck with no errors). The rules are general. Strobist
examples are marked *e.g.*.

---

## 1. Principles

1. **Download once, then build offline.** Every source page and image goes into a
   local cache with a manifest. Each later step reads only the cache, so rebuilding takes
   seconds and doesn't touch the network.
2. **Never edit the source.** Every cleanup is code that runs on the cached copy. You can
   always change your mind and rebuild.
3. **Separate normalising from removing.**
   - *Normalising* (rebuilding paragraphs, headings, figures) must not change a
     single visible character. Check it: compare the visible text, with whitespace
     removed, before and after, and warn on any difference.
   - *Removing* (blog chrome, stale notes) is deliberate, runs after that check, and
     each pattern has its own test.
4. **The reading order is fixed. Navigation is a separate layer.** Groups, indexes and
   short titles live in a hand-editable data file (`topics.yaml`). They never reorder the
   book.
5. **Account for everything.** Every post and image has a status (`ok`, `fallback`,
   `manual`, `stuck`, `skipped`, `missing`). Nothing goes missing silently.
6. **It's a book, not a website.** Anything that only makes sense on the web goes: dates
   under titles, "Next:" links, comment prompts, "click to enlarge", share buttons.
7. **Validate on every build.** epubcheck with 0 errors, a test suite, and a visual check
   in a browser preview and on a real reader.

---

## 2. Pipeline

```
fetch  ──►  cache/ + manifest.json          (network, run once, committed to git)
prepare ──► build/html/ + book.json         (cleanup, images, navigation; browser preview)
epub   ──►  Book.epub                       (wrapping: cover, front/back matter, metadata)
```

| Step | Owns | Does not do |
|---|---|---|
| `fetch` | Crawling, polite downloading, manifest, stuck list | Any rewriting beyond what is needed to find images |
| `prepare` | HTML cleanup, image conversion, link rewriting, part pages, navigation data, CSS | Cover, metadata, packaging |
| `epub` | Cover, title/rights/contents/colophon pages, spine, landmarks, metadata, split books | Content changes |

Wrap the steps in a **Makefile** so `make` only rebuilds when code, data or cache changed:
`make`, `make fetch`, `make split`, `make check` (epubcheck), `make test`, `make clean`.
Pass options through variables (`PREPARE_ARGS`, `EPUB_ARGS`).

**What goes in git:** code, tests, the cache and manifest, `manual_images/`,
`stuck_images.tsv`, `topics.yaml` and the specs. **Ignored:** `build/` and `*.epub`.
Everything can be regenerated from what is committed.

---

## 3. Phase 0: scope the book

Before writing code, decide:

- **Parts and their order.** *E.g.* Lighting 101 → 102 → 103 → On Assignment → Cookbook.
- **How you find each part's content, and what you check it against.** Use two
  independent sources. *E.g.* follow the "Next:" chain from the course intro, then check it
  against the author's sidebar lists. The author's curated order wins; posts only the crawl
  found go at the end; every difference is printed (`reconcile()`).
- **Rights.** Personal copy only? Say so on the rights page and in `dc:rights`.
- **Outputs.** One big book, one book per part (`--split`), or a subset (`--parts`).

Write a short **design spec** (`docs/.../specs/`) and an **implementation plan**
before each major stage. This repo had two rounds: (1) reading experience, (2) navigation
and visuals.

---

## 4. Phase 1: fetch the source

### Being polite and robust
- Throttle per host (base delay of about 1 s), with a distinct User-Agent.
- Retry 429/5xx with exponential back-off (5 s doubling, capped at 120 s), honour
  `Retry-After`, and slow a host down for the rest of the run after a 429.
- **Circuit breaker** for hosts that refuse everything: after N failures in a row, give
  each remaining item a single quick attempt instead of the full back-off, so the run
  finishes in minutes, not hours. *E.g.* Google's `blogger_img_proxy`.
- Cache by a hash of the normalised URL. Cached files are never downloaded again.

### URL normalisation (do it early, use it everywhere)
One `norm_url()` that maps every variant to one canonical form: `http`/`https`,
`www.`, country domains (`blogspot.fr`), query strings, and a **stray trailing slash**
(`post.html/`). Internal links that fail to normalise end up pointing to the web
instead of the chapter.

### Images: best size, with fallbacks
- Prefer the full-size image the photo links to. If it can't be downloaded, use the
  page-size image (`fallback`) and record that.
- Match images to manifest entries **by their URLs, not by position**. A change in
  trimming must never shift photos between slots.

### Stuck images
- After N attempts, an image is **stuck**: list it in `stuck_images.tsv` (id, page URL,
  full-size link, post title, post URL) and never request it again (delete the line to
  retry).
- Get them another way (browser, Flickr, Wayback Machine) and save them as
  `manual_images/<id>.<ext>`. `prepare` picks them up automatically.
- A browser agent can do the hand-fetching: write it a step-by-step instruction file
  (see `claude_desktop_get_stuck_images.md`) with an ordered list of sources, the exact file
  names, and a time limit per image.

The fetch step should end with a **report**: posts missing, images ok / fallback /
manual / stuck. The full build refuses to continue if a post is missing (`--allow-missing`
to override).

---

## 5. Phase 2: structural trimming (`trim_body`)

This step runs in **both** `fetch` and `prepare`, so both see exactly the same `<img>`
tags.

- Delete `script`, `style`, `form`, `noscript`, `ins`, `button`, `input` and HTML comments.
- Turn typed dividers (`__________`) into real `<hr/>`, and keep the content after them.
  It is often lesson material, not a footer.
- Replace embedded videos (`iframe`, `embed`, `object`, `video`) with
  `<p class="video">[Video: <a>url</a>]</p>`.
- Find the post body and title with a list of selectors, most specific first.

---

## 6. Phase 3: normalise the markup (`clean_body`)

Goal: turn the old web markup (text split by `<br/>`, `<font>`, empty `<div>`s) into a
flat list of semantic blocks that e-readers can typeset:
`<p>`, `<h2>`, `<div class="figure">`, `<hr class="break"/>`, `<blockquote>`,
`<div class="center">`, plus tables, lists and video paragraphs kept as they are.

Rules, in order:

1. **Paragraphs:** group inline content into `<p>` and split on **two or more `<br/>`**. A
   single `<br/>` inside a paragraph stays. Block containers (`div`, `p`, …) also end a
   paragraph.
2. **Headings:** `<font size≥4>` (or `+1` and up) becomes `<h2>` **only when it stands
   alone on its line** and holds no image or block and at most 150 characters. Inside a
   sentence, only its content is kept.
3. **Legacy tags:** `font size 1–2` → `<small>`; other `font` unwrapped; `center` →
   `div.center`; `strike` → `s`; `u` unwrapped; empty `span`/`div` unwrapped; `<a name>`
   with no `href` unwrapped.
4. **Figures:** an image alone in a paragraph → `<div class="figure"><img/></div>`. An
   `<a>` whose only content is an image is replaced by the image.
5. **Section breaks:** every `hr` → `hr.break`; the `br`s around it go; consecutive breaks
   merge into one; breaks at the start or end of a post are dropped.
6. **Formatting that spans paragraphs** (`<i>` across a `<br/><br/>`) is split into one copy
   per paragraph, then adjacent identical tags are merged back (`<i>a</i><i>b</i>` →
   `<i>ab</i>`). Copies never duplicate `id`s.
7. **Attributes:** strip presentational ones (`style`, `width`, `align`, `class`, `id`,
   `target`, `data-*`, …) and any attribute whose **name isn't valid XML**. *E.g.* a
   source typo `target-'_blank'` made a whole chapter unparseable (epubcheck RSC-016).
8. **Links:** internal links → the book's chapter file; other relative links → absolute;
   links with non-web schemes (`feed://`, `javascript:`) → plain text.

**Check:** `visible_text(before) == visible_text(after)`, or warn with the file name.

---

## 7. Phase 4: remove blog chrome (`drop_blog_chrome`)

This is where most of the later polishing went. Do it **iteratively**:

```
build → read the book (browser preview + e-reader) → spot a recurring bit of noise
      → grep the whole cache for every variant
      → write the narrowest pattern that catches them
      → add a "drop" test AND a "keep" test (a real sentence that looks similar)
      → rebuild, spot-check, commit (one kind of noise per commit)
```

What was removed in Strobist (look for the same kinds of noise in any blog or web source):

| Category | Examples | Guardrail |
|---|---|---|
| Sequential navigation | `Next: <link>`, `NEXT – <link>`, `Next (OA):`, `COMING NEXT:`, `More: <link>`, Next headings | The line must be **mostly a link** (link text ≥ half the line); a plain "Next: title" is dropped only as the post's final block |
| Related links | `Related posts:` labels, `:: <a>Blog</a> ::` link lists | Text with `::` that isn't only links stays |
| Footers | Twitter discussion prompts, "published as an entry in the Cookbook", `FROM: …` | Anchored patterns (`^`) |
| Calls to comment | "feel free to … in the comments", "hit us with a comment", "comments will be moderated" | One regex per phrase family |
| Enlarge asides | "(Click here to see it bigger.)", "Click the pic to see it bigger" | Only the aside is cut; the rest of the paragraph is kept |
| Opening summary | `Abstract: …` as the **first** block | The same word later in the post stays |
| Edit notes | "This post was updated on …", an opening "UPDATE: Adds …" | Only in the first two blocks; updates with real content stay |
| Stale teasers | "Coming next will be a whole new section…" (wrong once the book's order differs) | |
| Metadata under titles | Date, "source" link | The source and author are credited on the title, rights and colophon pages instead |
| Dangling breaks | An `hr` left at the start or end after the removals | Run last |

**Rule of thumb:** when in doubt, keep. A leftover "Next:" line is a minor annoyance,
while a missing paragraph of the lesson loses actual content.

---

## 8. Phase 5: images for e-readers (`process_image`)

- Fit within **1600 px on the longest side and 4 megapixels**. **Never enlarge.**
- **Baseline JPEG** (`progressive=False`). Older Kindle and Adobe-engine readers mishandle
  progressive JPEGs.
- `optimize=True`; no EXIF or ICC profile; convert to RGB; **keep greyscale as `L`**; flatten
  transparency onto white; take the first frame of animated GIFs.
- **Tune quality by measuring the file size.** *E.g.* q82 → 59 MB, q80 → 54 MB, q60 → 37 MB with no
  visible loss on a reader. Default 60, configurable (`--quality`, `--max-side`,
  `--max-pixels`).
- Number output files sequentially (`images/img00001.jpg`) and deduplicate by source.
- Record page-size fallbacks per post. The colophon counts them.

---

## 9. Phase 6: book structure and wrapping

### Reading order (spine)

| # | Page | Semantics |
|---|---|---|
| 1 | Cover (`cover.xhtml`, full-page SVG) | `cover-image` property, `epub:type="cover"`, landmark |
| 2 | Title page | `titlepage` |
| 3 | Rights page | `copyright-page` |
| 4 | **Contents** (short, one screen) | landmark `toc` |
| 5 | Part divider + overview (each part) | `part`; landmark `bodymatter` on the first |
| 6 | Chapters | `chapter`, full original title as `h1` |
| 7 | Find by Topic | `index` |
| 8 | About This Edition (colophon) | `colophon` |

The EPUB 3 nav document must be in the manifest, but it doesn't have to be in the spine.
Use your own short Contents page there instead.

### Cover (generated, no network)
- Pillow, 1600×2560: the photo fills the top ~64 %, a dark band below holds the title,
  subtitle and author. Use the first available system font (DejaVu / Noto / Liberation)
  and fall back to the default font with a warning.
- **Trim thin uniform borders** off the photo before cropping.
- Wrap the subtitle on its separators (`·`) instead of in the middle of words.
- The cover page is a full-page **SVG** (`properties="svg"` on the manifest item, and the
  `viewBox`/`preserveAspectRatio` case restored after the parser lowercases it). The
  `height: 100%` rule goes in a **cover-only stylesheet**, because on every page it can
  break pagination.
- Choose the photo with `--cover-photo <path | image id>`, with a sensible default (the first image
  of the book or part), and print a note if the cover ends up text-only.

### Front and back matter
- **Title page:** title, subtitle, author, source.
- **Rights page:** © holder, "personal copy, not for distribution", fetch date, build
  date.
- **Colophon:** how the edition was made, post and image counts, number of page-size
  fallback images (unique images, not `<img>` occurrences), and a note that links outside the
  book point to the web.

### Metadata
`dc:identifier` (stable, derived from the title), `title`, `creator`, `language`,
`rights`, `source`, `date` (fetch date), `description`, several `subject`s, and the cover
meta for EPUB 2 readers.

---

## 10. Phase 7: navigation (finding things fast)

Problem to avoid: a Contents page and reader menu listing hundreds of long, repetitive
titles that nobody reads.

- **Short titles** for menus and lists: strip the repeated series prefix
  (`Lighting 101:`, `On Assignment –`, `SLC-1A:`) by rule, with overrides in the data file.
  Chapter pages keep the full title.
- **`topics.yaml`** (tracked, hand-edited; posts identified by URL path):
  - `parts:` one description line per part (Contents page);
  - `groups:` per part, 4–8 topic groups (part overview page + reader menu); each post is
    in at most one group; unlisted posts go to "More", and the build prints them;
  - `index:` 20–30 practical topics → the best 3–12 posts from any part ("Find by Topic");
  - `titles:` short-title overrides, only where the rule gives an unclear title.
- **The first draft is made by an agent** that reads each post's title, `h2`s and first ~800
  characters. **Then you review and edit it.**
- Within a group, posts are always shown **in book order**. Groups appear in file order.
- **The reader menu must follow the reading order** (epubcheck NAV-011). Groups that are
  scattered through the book (*e.g.* On Assignment subjects) are grouped by year in the
  menu instead; the subject groups stay on the overview pages and in the index.
- Degrade gracefully: if `topics.yaml` is missing, the book still builds with flat lists,
  no index, and rule-based short titles. A malformed file is a hard error; unknown or misplaced
  paths only produce warnings.

---

## 11. Phase 8: stylesheet for e-readers

- **No `font-family` on `body`**, so the reader's font choice is respected. Headings in
  sans-serif are fine. All sizes in `em`; no fixed widths.
- Paragraphs: `margin: 0 0 .8em; text-indent: 0; widows: 2; orphans: 2`. Paragraphs
  separated by space are easier to scan in instructional text than indented ones.
- Headings: `page-break-after: avoid` and no hyphenation.
- Figures: centred, `page-break-inside: avoid`; `img { max-width: 100%; height: auto }`,
  `max-height: 95vh`.
- `hr.break`: a short centred rule (30 % width, 1.5em margins).
- Part, title and cover pages: centred, `page-break-before: always`.
- Hide the landmarks nav. Remove list bullets in navigation lists.
- Put a **separate `preview.css`** (max-width body, prev/next `nav.browse` bar) in
  `build/html` for browser checks only. The `epub` step strips `nav.browse` and doesn't
  ship that CSS.

---

## 12. Phase 9: validate

Every build:

1. **`make test`**: unit tests for each cleanup rule (drop *and* keep cases), image
   fitting (wide, tall, huge, tiny, greyscale, baseline, no EXIF), short titles,
   topics loading, EPUB structure (spine, nav nesting, index page).
2. **`make check`**: epubcheck, **0 errors**. Errors met on this project:

   | Code | Cause | Fix |
   |---|---|---|
   | OPF-043 / RSC-032 | ebooklib guessed `text/html` from `.html` file names | Declare every page `application/xhtml+xml` explicitly |
   | RSC-016 | Attribute name that isn't valid XML (`target-'_blank'`) | Drop attributes that fail an XML-name regex |
   | NAV-011 | Reader menu not in reading order | Menu must follow the spine; regroup scattered groups |
   | (cover) | SVG attribute case lost by the HTML parser | Restore `viewBox` / `preserveAspectRatio` after parsing |

3. **Read the build output**: "text changed during clean-up" warnings, posts in "More",
   unknown paths in `topics.yaml`, stuck images.
4. **Look at it**: open `build/html/index.html` in a browser; check the cover, Contents,
   a part overview, Find by Topic, and posts with many `<hr>`/`<font>` tags. Then check on a
   real e-reader.
5. **Check the size.** Keep it reasonable for sideloading (*e.g.* 37 MB for 273 posts and 1,158 photos).

---

## 13. Working method with Claude

- **One concern per commit**, with a message saying what changed in the *book*
  ("Drop the 'Abstract:' summary that opens Lighting 101/102 posts"). Explain the reason in the
  body when it isn't obvious (epubcheck code, size measurement).
- **Spec → plan → implement → review** for each major stage. Keep the specs in
  `docs/`. They are the memory of why things are the way they are.
- **Feedback loop for cleanup:** point at an example of noise in the book; ask Claude to
  find *every* variant in the cache before writing the pattern, and to add a keep-test.
- **Hand off what code can't do:** stuck downloads go to a browser agent with a written
  procedure; editorial grouping is drafted by an agent and reviewed by you.

---

## 14. Checklist for a new book

**Setup**
- [ ] Parts, order and a second source to check the order against
- [ ] Rights statement and intended use
- [ ] Repo with `.gitignore` (build output ignored, cache committed), Makefile, tests folder
- [ ] Design spec for the first stage

**Fetch**
- [ ] Canonical `norm_url()` (scheme, `www`, country domains, trailing slash, queries)
- [ ] Throttling, back-off, `Retry-After`, circuit breaker
- [ ] Cache + manifest with a status for every post and image
- [ ] Stuck list + `manual_images/` + hand-fetch procedure
- [ ] Fetch report: 0 missing posts; stuck images handled or accepted

**Clean**
- [ ] `trim_body`: scripts, comments, forms, typed dividers → `hr`, videos → links
- [ ] `clean_body`: paragraphs, headings, figures, breaks, legacy tags, attributes, links
- [ ] Text-preservation check: no warnings (or each one understood)
- [ ] `drop_blog_chrome`: loop until a read-through finds no web leftovers
  (next/prev links, related links, footers, comment/share prompts, "click to enlarge",
  abstracts, update notes, stale teasers, dates)

**Images**
- [ ] 1600 px / 4 MP, never enlarged, baseline JPEG, no EXIF, greyscale kept
- [ ] Quality chosen by measuring the file size

**Book**
- [ ] Generated cover (trimmed photo, SVG page, cover-only CSS)
- [ ] Title, rights, short Contents, part overviews, Find by Topic, colophon
- [ ] Landmarks and full metadata
- [ ] `topics.yaml` drafted by an agent and reviewed by you; menu in reading order
- [ ] Reader-friendly CSS (no body font, em units, spaced paragraphs)

**Ship**
- [ ] `make test` green
- [ ] `make check`: 0 epubcheck errors
- [ ] Browser preview + real e-reader read-through
- [ ] Split books (`make split`) if wanted
