# CLAUDE.md

## Keep the pipeline presentation current

`docs/pipeline-presentation.html` is a slide deck that explains the pipeline. Update it in the
same change whenever you change any of these:

- the `init` or `build` steps
- the Claude loop
- the gates
- the CLI commands or flags
- the `book.yaml` schema

Check its `book.yaml` example field by field against `src/gutenpub/config.py`.
