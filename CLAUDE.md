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

## Archive OpenSpec changes, then push and open a PR

Before you push a branch, archive the OpenSpec changes it completes (`openspec-archive-change`).
This syncs their delta specs into `openspec/specs/`. Commit the archive on the same branch.
Then push the branch and open a pull request into `main`. Never push to `main` directly.
