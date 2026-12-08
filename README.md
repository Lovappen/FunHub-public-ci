# FunHub verification

This public repository runs source-level verification of pinned private source on disposable GitHub-hosted Ubuntu runners.

- **Server** compiles and runs Maven tests on Java 17, including three login and account ownership replays with in-memory H2. The public log reports test counts and a fixed failure phase if available.
- **Guest** typechecks TypeScript (`npm run check`), runs authentication, shared sign-in routing, back-gesture/surface-back loopback, and all standalone FunHub JS unit tests on Bun 1.3.9, and validates compositor script syntax and upstream-skip guards. Public output reports only sanitized stage names, pass/fail status, exit codes, and aggregate test counts.
- **Host** resolves the pinned Flutter and Pocket dependencies, applies compatibility patches, and compiles and runs host configuration tests using a source manifest fixture.

## Run a verification

1. Update `source-pins.json` on the protected `main` branch with the reviewed full SHA of FunHub and its pinned TFTC dependency.
2. Set the public repository's `POCKET_SOURCE_DEPLOY_KEY` Actions secret to the private half of the read-only deploy key installed on PocketFlutter/Pocket (required only when running the `host` lane).
3. From a trusted local checkout with GitHub CLI authenticated, run `python3 snapshots.py dispatch` to verify all three lanes, or `python3 snapshots.py dispatch --lane guest` to issue only the FunHub snapshot and run JS verification in isolation. The login needs read access to the required Lovappen source repository (or repositories) and permission to set secrets and dispatch the public workflow. An optional `FUNHUB_SNAPSHOT_READ_TOKEN` environment variable can provide a separate fine-grained token limited to **Contents: read** on the private source repositories.

The dispatcher reads the pins from public `main`, requests short-lived signed download redirects from the GitHub API, privately sets the corresponding Actions secrets, and triggers the workflow. Source-read credentials stay on the maintainer's machine. The URLs are valid for approximately five minutes. Rerun the dispatcher if a job ever queues past expiry. A new dispatch replaces the old snapshots, so use one dispatch at a time.

Each runner enforces `workflow_dispatch` on `refs/heads/main`, rejects fork repositories and debug logging (`runner.debug`), verifies the HTTPS download host and pinned URL path before downloading, and checks the archive's repository directory and commit prefix before extraction. All command stdout and stderr are redirected to `$scratch/private.log`, and an `if: always()` step removes `$scratch` before the job exits. The workflow has no PR/push trigger, artifact upload, public release, or persistent cache.

## AR verification lanes

A dedicated AR verification workflow ([`verify-ar.yml`](.github/workflows/verify-ar.yml)) runs independently from the main `verify.yml` matrix without touching `source-pins.json` or the default snapshot secrets. It currently defines two jobs: `verify-ar` (host) and `verify-ar-guest` (TypeScript + `shared/ar-interaction` bun tests).

1. Update `source-pins-ar.json` on the protected `main` branch with the reviewed full SHAs for FunHub and its pinned TFTC dependency.
2. Dispatch [`verify-ar.yml`](.github/workflows/verify-ar.yml) using the `AR_` secret prefix:
   ```sh
   python3 snapshots.py dispatch --pins source-pins-ar.json --workflow verify-ar.yml --secret-prefix AR_
   ```
3. **`verify-ar` (host)** extracts snapshots via `AR_FUNHUB_SOURCE_SNAPSHOT_URL` and `AR_TFTC_SOURCE_SNAPSHOT_URL`, stages the pinned Pocket/Flutter host environment, runs the baseline host configuration tests, and collects aggregate results for Flutter `ERROR`-level analysis diagnostics, FunHub pocket host suites, and optional Pocket package/host/Bluetooth Dart test suites (reporting `skipped` when absent on older baselines). Public logs report only stage/check statuses, exit codes, error code counts, and per-suite basename `pass/fail/skip` counts.
4. **`verify-ar-guest` (guest)** extracts the FunHub snapshot via `AR_FUNHUB_SOURCE_SNAPSHOT_URL`, installs `FunHub/js` dev dependencies with `npm ci --ignore-scripts`, runs the TypeScript check (`npm run check`), and—when `shared/ar-interaction` contains `*.test.ts`—runs `bun@1.3.9` tests with JUnit reporting (or prints `AR gameplay tests: skipped (absent)` otherwise). Public logs report only stage statuses, exit codes, and per-file basename `pass/fail/skip` counts.
