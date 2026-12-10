# Native release candidate and Regression/lno cutover

The **native-v0.1.0-rc.1** prerelease pins the controller source and publishes
the release archive, its SHA-256 checksum, and the Python bootstrap installer.
The bootstrap installs this named release by default. An archive can also be
installed offline using its expected SHA-256. Existing results stores stay
outside the installed code. Python replaces the generated dashboard launcher,
the documented H20 forwarding executable, and the fixed Java dTM worker
launcher. Existing captured Bash recipes still run in Bash. The staged
site-specific H20 test launcher retains its original contract.

## Qualify the checked-in campaign slice

This pilot selects **bug15841.c** and **bug16160.c** from the tracked
**Regression/lno** unit referenced by **cti_regression/cti_regression.opt**.
The historical lane uses Perl Test Manager with a shell variable expansion in
the selection. The native [run.opt](run.opt) uses literal selection and the
[registered regression worker](regression-suite.json). Both lanes read the
same source, per-case settings, and approved master bytes from the pinned
Git tree. The worker here is Linux ARM64 GCC. The original sample also names
Open64-specific defaults and other units. This qualification applies to the
selected GCC profile and leaves the historical profile available for review.

From the repository root, use the local B06 native worker and the isolated
legacy validation worker built for FT01–FT03.

```sh
python3 -B validation/perl-free/build_release.py --output /private/tmp/opencti-native.tar.gz
PYTHONPATH=. python3 -B validation/native-release-cutover/check.py --archive /private/tmp/opencti-native.tar.gz
```

The check uses disposable stores and network-disabled worker containers.
It compares case selection, essential compile, link and run commands,
verdicts, raw output and retained master identity. It then installs the
archive, submits a deliberate private baseline mismatch from the dashboard API,
collects it, and opens a separate Docker session from the saved bundle.
The session reruns compile, run and comparison using the captured environment.
B02 live H20, SSH, and deployed Terminal verification belongs on the
verification computer.

## Select an explicit compatibility reader

Checkout and packaged resolution both use native options by default.
On a full source checkout, use **--stock-defaults** for literal packet options
over historical stock defaults, or **--trusted-legacy-options** for a reviewed
legacy packet that needs shell evaluation inside the isolated stock worker.
Existing pinned compatibility plans retain their original reader. The native
package rejects both legacy switches.
