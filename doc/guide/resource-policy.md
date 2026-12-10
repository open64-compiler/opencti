# Configure OpenCTI resource limits

[Documentation home](index.md)

Set resource limits once in OpenCTI's local configuration. The policy applies when OpenCTI resolves a new Local Docker plan. Use provider defaults for every newly resolved Local Docker test and an Open64 DSL override for cases that need more space or time.

## Create the configuration file

On macOS, save `config.json` under `~/Library/Application Support/OpenCTI/laptop/`. On Linux, save it at `$XDG_CONFIG_HOME/opencti/config.json`, or `~/.config/opencti/config.json` if `XDG_CONFIG_HOME` is unset. Keep the configuration outside the source checkout. The dashboard and native plan resolver discover the file automatically. To use a different file, pass `--config /absolute/path/config.json` to the dashboard and to the command that resolves plans.

If you already have a configuration file with a `port` entry, add `resources` alongside it. This example is for a MacBook with a native Linux ARM64 Docker engine and an ARM64 worker image. Use `linux/amd64` on a native AMD64 Docker worker.

```json
{
  "resources": {
    "local-docker": {
      "platform": "linux/arm64",
      "defaults": {
        "capture_mib": 32,
        "file_mib": 64,
        "timeout_seconds": 180
      },
      "harnesses": {
        "open64-dsl": {
          "capture_mib": 256,
          "file_mib": 320,
          "memory_mib": 8192,
          "timeout_seconds": 900,
          "phase_timeout_seconds": 180
        }
      }
    }
  }
}
```

Provider defaults apply before the harness-specific settings. Fields that the file omits use the existing worker defaults. An explicit application `--resource-profile` or a qualified worker registration can supply its own setting, including a required platform. OpenCTI verifies the selected image against the native worker platform. SSH and Slurm keep their provider-specific configuration.

## Choose the limits

| Setting | Meaning | Allowed values |
| --- | --- | --- |
| `capture_mib` | Maximum retained evidence archive for one attempt, including tar overhead | 2–256 MiB |
| `file_mib` | Maximum file size the worker can write, including the evidence archive | 8–512 MiB |
| `timeout_seconds` | Deadline for the worker process | 5–1800 seconds |
| `phase_timeout_seconds` | Timeout ceiling for a local phase. For Open64 DSL, it also supplies the default when a phase omits its timeout | 1–900 seconds and shorter than the worker deadline |
| `memory_mib` | Docker memory limit | 128–8192 MiB |
| `cpus` | Docker CPU limit | 1–8 |
| `pids` | Docker process limit | 32–1024 |
| `tmpfs_mib` | Size of the worker's temporary filesystem | 32–4096 MiB |

Set `file_mib` at least as high as `capture_mib`. Leave space in the capture budget for the generated scripts, saved environment, and logs in addition to the largest output. Allow enough space in Docker Desktop and the local results store for retained artifacts and private replay copies. A DSL phase can request a shorter timeout in its manifest. With no configured DSL phase timeout, OpenCTI keeps the usual 30-second default, up to the applicable worker deadline, and accepts explicit phase timeouts up to the applicable ceiling.

## Resolve and check a new plan

Resolve your input packet as usual from your OpenCTI checkout.

```sh
state_dir="$HOME/Library/Application Support/OpenCTI/laptop/state"
image_id=$(docker image inspect --format '{{.Id}}' your-compiler-image)
python3 -m cti.native_catalog --state-dir "$state_dir" resolve \
  --archive ./inputs.tar --image "$image_id"
```

The command prints the plan ID and its effective `resources`. Run `python3 -m cti.native_catalog --state-dir "$state_dir" show PLAN_ID` to inspect it again. Submit from that plan using the usual workflow. After changing the configuration, resolve a new plan to pick up the new limits. Existing plans, queued submissions from those plans, and retained evidence keep their pinned settings.

On a failed attempt, use the individual artifact download for a large file or **Download session bundle** to carry the saved work and inputs into a private debugging session. The session bundle has room for the pinned capture plus the original inputs and replay metadata. A compatible local Docker worker and the pinned image are still required. See [Open a debugging session](debugging-sessions.md).

[Isolated capture, download, and replay check](../../validation/resource-policy/README.md)
