# Named compiler baseline acceptance

Run from an OpenCTI Git checkout on a local ARM64 Docker host with the qualified `opencti:b06-regression` fixture image already loaded.

```sh
python3 -B validation/named-baselines/check.py
```

The check creates three disposable compiler images and a private results store. The compiler wrappers deliberately reject different cases from the same two-case LNO suite. One experimental submission is compared against both approved versions through the local execution provider. The check also verifies coverage, the Run matrix and Results links, alias movement and submission retry, ordinary retention, administrator authentication, a blocked prune while a reference is in use, and pruning an unreferenced retired reference while preserving the other results. Docker builds and workers use isolated runtime fixtures and no remote provider.

To drive Submit tests in headless Chrome as part of the same check, set `CTI_PLAYWRIGHT_MODULE` to an installed `playwright-core` module and `CTI_CHROME_PATH` to the Chrome executable. The browser selects both aliases, checks coverage, submits once, and follows the comparison link from Run matrix.
