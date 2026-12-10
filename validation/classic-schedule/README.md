# Classic schedule React parity

The check exports a trusted copy of the Classic schedule with the local Perl tool. It runs the original CGI against copied Phase 0 schedule logs and starts an isolated Python dashboard with the exported JSON. The browser compares the rendered schedule matrix with the original page and checks that an updated summary log appears without re-exporting the schedule.

Run from the checkout with the Classic Perl CGI dependencies and Chrome or Chromium installed.

```sh
npm --prefix web ci
npm --prefix web run build
python3 validation/classic-schedule/check.py
```

Set `CTI_CHROME_PATH` if Chrome is installed outside the usual macOS application path. See [compact results](result.json) for the checked display modes.
