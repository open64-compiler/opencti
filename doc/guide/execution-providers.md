# Execution provider interface

[Documentation home](index.md)

Local Docker, SSH, Slurm, and Java dTM expose the same lifecycle operations through
`/v1/execution-providers`. Each provider still uses its existing durable
controller, job identities and retained artifacts. The shared interface
presents those jobs consistently. Test discovery and the eligibility of an
individual case stay in the [test catalog](test-catalog.md).

The provider IDs are `local-docker`, `ssh` for RISC-V SSH, and `slurm` for
the H20 deployment. The opt-in local ARM64 [Java dTM provider](dtm-native-provider.md)
uses `java-dtm`. These are interface IDs. In a submission, `machine`
is the actual target ID from that provider's capabilities, such as `local`,
`riscv-ssh`, or a site-configured Slurm machine.

## Lifecycle operations

All paths below are relative to `/v1/execution-providers`. Use the existing
local-service write intent and authorization for POST requests. The response
uses the normal OpenCTI API envelope. Earlier dashboard and provider routes
continue to use the same job records.

| Operation | Method and path | Meaning |
| --- | --- | --- |
| Discover providers | GET (base path) | List the provider IDs under the common interface version. |
| Read capabilities | GET `/{provider}/capabilities` | List the provider's machines, compiler profiles and operation availability, with a reason when cancellation is unsupported. Reading this data does not contact a worker. |
| Check prerequisites | POST `/{provider}/check` | Send `{"machine":"…","compiler":"…"}`. Local Docker requires the registered image ID. SSH can omit the profile to check the gateway connection alone. Slurm reports checks deferred until allocation. |
| Submit | POST `/{provider}/jobs` | Submit a test selection with `request_id`, `machine`, `compiler`, and `tests`, plus supported preset or option fields. The controller persists a submission before acknowledging it. |
| Query | GET `/{provider}/jobs/{id}` | Read the durable state last observed by the controller, with separate child entries if a selection created multiple jobs. |
| Cancel | POST `/{provider}/jobs/{id}/cancel` | Request cancellation of the existing submission. Check capabilities first. The response distinguishes a request from its confirmed outcome. |
| Collect | GET `/{provider}/jobs/{id}/results` | Read what the controller has already verified and retained locally. It does not start jobs, poll workers, or trigger another transfer. |

Use a 32-character lowercase hexadecimal request ID. Retry with the same ID
and unchanged selection after a lost response. A repeated ID and altered
selection are rejected. A genuinely new run needs a new request ID.
A ticket belongs to its original provider. Supplying it to another provider
does not route, cancel or copy that job.

Here is a Local Docker submission body. Choose the actual machine, pinned
image, and registered test IDs from **Submit tests** or its catalog API.

```json
{
  "request_id": "11111111111111111111111111111111",
  "machine": "local",
  "compiler": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "tests": ["Regression/Example/hello.c"],
  "preset": "Suite defaults"
}
```

## Cancellation and evidence

**Local Docker** records a durable cancellation request for the existing
native run. A queued run observes it before dispatch. An executing run
stops through the native controller and may finish incomplete with partial
evidence. **Slurm** withdraws an undispatched child in the queue or sends
cancellation for the known reservation. The remote controller continues
reconciliation and collection. A cancellation request may race with a job
that finishes first. Keep querying until the controller records the outcome.

**Java dTM** queues the child job in the isolated Java scheduler and runs qualified
plans through the native Local Docker harness. Its scheduler task ID is returned
in `scheduler_job`. Java cancels a pending task or signals the Python controller
to stop the running plan and preserve available evidence.

**RISC-V SSH** advertises cancellation as unsupported. The current worker
gateway does not acknowledge a durable cancellation request. The common
cancel endpoint returns `cancellation_unsupported` for an existing SSH job,
which can still be queried or collected. A disconnected worker keeps the
same job identity and can show `unknown` until polling reconnects.

A query summarizes child states such as `queued`, `running`, `cancelling`,
`collecting`, `unknown`, or a terminal outcome. Use each child's state and
`cancel_requested` flag when a selection spans multiple runs.

Each child query also includes a \`lifecycle\` object with separate fields for submission, execution, transfer, and publication. Slurm includes the reservation ID once it is pinned locally, including while acceptance is uncertain. For example, a Slurm job can be \`completed\` on the scheduler while transfer is \`retrying\` and publication is \`pending\`. A verified publication means the provider has committed the available per-test manifest. Replay qualification is reported independently in the attempt's [evidence contract](immutable-evidence.md#read-the-evidence-contract).

On SSH, reconnect with the existing submission ID. OpenCTI keeps the last verified execution observation while retrying collection, commits the final job receipt with its artifacts, and can repair an older unfinalized receipt from matching committed evidence. Opening a new browser session or repeating a status or results request reads these same records.

A collection receipt is separate from the run state. It reports `pending`,
`partial`, `verified`, or `unavailable`, with available attempt IDs, artifact-index URLs, and
dashboard result links. A verified receipt can contain a failed test or an
unrun preflight diagnostic. A terminal job may have no evidence, for example
a Slurm job withdrawn before dispatch. The collection endpoint reads the
committed results store and can be retried safely. Existing provider
controllers continue to own transport retries, acknowledgement, and cleanup.

## Implementing another provider

Implement the common `ExecutionProvider` protocol and keep provider-specific
commands and ticket persistence inside the adapter. Supply capabilities
without executing a test. Validate a new selection from registered
configuration, create or reuse its durable ticket, and project progress and
retained evidence through the common interface. Expose cancellation only
when the provider can stop or reconcile its own job safely. A results-only
service can expose prior status and evidence while rejecting new writes.

See [worker readiness](worker-readiness.md) for prerequisite states and
[evidence preservation](immutable-evidence.md) for immutable attempt inputs
and replay. The local acceptance fixtures use simulated worker results.
