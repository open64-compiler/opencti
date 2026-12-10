# Classic annotation and import parity

Run the stock Classic editor and import utility from the merge of PR #54 against disposable copies of the Phase 0 failure fixtures. The same starting records are exported for a local React dashboard. The browser performs equivalent edits and the check compares the resulting log bindings, test names, failure types, diagnostic text, comments and dates after each write.

```sh
npm --prefix web ci
npm --prefix web run build
CTI_CHROME_PATH="/path/to/chromium" python3 -B validation/classic-annotations/check.py
```

The check covers selected and schedule-wide adds and deletes, diagnostic and comment expansion, regular-expression matching, the missing-diagnostic special case, and an import that replaces destination entries. It also checks scoped links, preview conflicts, origin and intent checks, stale log handling, and persistence after restart. The disposable Classic executables are disabled before React runs, and the copied evidence and exports must retain their hashes.

[Compact run evidence](result.json)
