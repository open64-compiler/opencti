# Local resource policy qualification

The check uses the existing B05 Docker fixture image and a disposable results store. It resolves an application with the provider defaults and a two-case Open64 DSL packet with an override. A synthetic DSL program writes a 40 MiB output and compares it against a retained oracle. The program exercises OpenCTI's native DSL runner and uses Python for the fixture's compute step.

```sh
# Build this image only if you do not already have the existing B05 fixture.
docker build -f validation/cutover/Dockerfile -t opencti:cutover-local validation/cutover
python3 -B validation/resource-policy/check.py
```

The check changes the configuration, resolves another plan, removes the packet, and runs the first pinned plan. It downloads the individual artifact and session bundle over the local service, then repeats the failure in a separate Docker session with the original oracle mounted read-only. The check verifies the artifact digest in both workspaces and removes the private session.

[Compact run evidence](result.json)
