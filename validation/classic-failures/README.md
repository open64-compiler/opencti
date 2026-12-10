# Classic failure view parity

Run the browser check against an isolated copy of the Phase 0 Classic dashboard fixture. The oracle is the Classic failure CGI at the merge of PR #53. The checker gives each CGI request a fresh copy of the fixture caches because the Classic page can update them while rendering. It removes the copied executable schedule and caches before starting the React dashboard, which then reads only registered JSON and copied logs.

```sh
npm --prefix web ci
npm --prefix web run build
CTI_CHROME_PATH="/path/to/chromium" python3 validation/classic-failures/check.py
```

The browser compares which buckets and failures are visible, their order, known-failure annotations, and the original Classic per-test detail URLs. It also checks schedule navigation, filters after a reload, the ASCII download, and links for rerun logs and known-failure edits. It verifies the opaque URL sent to the native Terminal handler using disposable capture IDs. It does not start macOS Terminal or launch a replay container.

The check changes a copied cache entry while keeping its log digest valid, restores the export by atomic replacement, and then reuses a copied weekday log slot without changing its modification time. The browser must remove unverified debugging links and restore them when the matching export returns.

[Compact run evidence](result.json)
