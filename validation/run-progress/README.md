# React run-progress acceptance

The existing Python service serves the React bundle locally. A packaged installation can show progress without Node.js or network access in the browser.

Rebuild the frontend with:

```sh
npm --prefix web ci
npm --prefix web run build
```

The browser check needs a locally loaded Linux ARM64 GCC image and an installed Chrome or Chromium executable. Set `CTI_CHROME_PATH` if Chrome is installed outside its default macOS location. Run from the repository root:

```sh
python3 validation/run-progress/check.py --image opencti:b06-regression
```

The check submits two scratch tests through the normal dashboard. It follows the Run matrix link to the progress view, opens the deliberately failed test's private session while its sibling is still running, and reproduces the mismatch from its captured baseline. It checks the saved baseline, simulates a temporary fetch error and reload, follows the original attempt details link, and verifies the final counts. The temporary results store and replay session are removed on completion. [Compact results](result.json)
