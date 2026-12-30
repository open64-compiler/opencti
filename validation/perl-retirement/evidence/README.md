# Perl-free acceptance after PR #140

Phase 0 covers `6055d843c796f167f4a5216e8cbdf245eaf9fef1`. The workstation ran
`0799fc33a2c58d7c1e9b6487b8b16e44ba33ac19` locally. The only differences
are the workflow file and standalone qualification script. The controller,
worker and tests are identical. Both revisions build on PR #140 (`e08e0d7`).
The evidence commit itself is outside the recorded tree.

[Phase 0](phase0-current.json) records all six successful checks and the
5,205 tracked paths at that revision. To qualify another revision, use the
[Phase 0 instructions](../../phase0/current.py) and write the new report outside
the checkout. Historical comparisons retain their original source pins.

[Open64 results](open64-results.csv) cover seven dTM jobs on the physical
Linux/amd64 gpu-workstation using the approved Open64 build. All 87 unique
tests passed with the same verdicts as the PR #140 run. The suite includes
84 compile-only cases and three LNO cases that also link, run and compare.
The attempt column identifies the dTM execution for each case.

The worker used image
`sha256:221916f456dfbbd325780f5b278dd11e8f698c66773387e6aa278745b6ee32cc`.
It ran as UID/GID 65534 with a read-only root filesystem, networking disabled
and no host mounts. The post-run audit found no Perl interpreter on PATH
and zero Perl matches among 7,624 filesystem entries. The worker had zero
restarts and no filesystem changes.
