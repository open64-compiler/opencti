# Compiler onboarding

Version 1.1 - December 14, 2026

## 1. Compiler onboarding

Input: a source checkout and build, or supplied compiler products, plus intended languages and targets. Output: a versioned compiler profile, an immutable tested-build identity, a prerequisite report and retained smoke evidence. A display name or --version string alone is insufficient.

| Profile field | Contract |
| --- | --- |
| Profile and build identity | Keep a stable logical compiler/profile ID. Record the exact revision, dirty diff, product/library digests or immutable image identity separately for each build. |
| Invocation | Record compiler/driver paths, working directory, argument vectors, language modes, optimization/debug options, environment and response-file inputs. Preserve the normal driver path. |
| Host and target | Identify host architecture/OS, target ISA/triple, ABI, data model, sysroot, linker/binutils and runtimes. Distinguish native, cross-compiled, emulated and hardware execution. |
| Dependencies and capability | Record plugins, auxiliary tools, supported modes and worker/toolchain profiles. A missing runtime blocks execution claims, not necessarily compilation. |
| Operational settings | Declare checkout/state/evidence locations, resource limits, reservations where required, time/retry budget and authorized mutation scope. Keep secrets outside shared profiles. |

### Verify before registering large suites

**1. Resolve identity.** Inspect the actual products and inputs. If a rebuild is authorized, record its source/options and resulting products; otherwise preserve the supplied build and identify gaps.

**2. Probe the claimed path.** Use a known source and expected result to check invocation and compilation. Check link and execution independently when required and available. Verify a known expected-diagnostic/negative case so a zero process exit cannot hide a broken oracle.

**3. Record readiness.** Mark each language/target/mode as verified, unsupported, blocked or not yet tested. Do not extrapolate one smoke result to all optimization levels, ABIs or target hardware.

**4. Freeze and reuse.** Associate the verified profile with the exact build identity and evidence. Revalidate affected prerequisites when products, dependencies, options or targets change; reuse authenticated evidence only when its recorded inputs still match.

Choose a deployed worker and qualify one test first. The [dashboard quickstart](https://github.com/open64-compiler/opencti/blob/master/doc/guide/web-dashboard-quickstart.md#test-your-own-compiler) covers Local Docker, Java dTM on ARM64, and a qualified local compile-only plan for a retained RISC-V case.
