# FunHub verification

This public repository runs source-level verification of pinned private source on disposable GitHub-hosted Ubuntu runners.

- **Server** compiles and runs Maven tests on Java 17, including three login and account ownership replays with in-memory H2. The public log reports test counts and a fixed failure phase if available.
- **Guest** typechecks TypeScript and runs selected authentication and navigation tests.
- **Host** resolves the pinned Flutter and Pocket dependencies, applies compatibility patches, and compiles and runs host configuration tests using a source manifest fixture.

## Run a verification

1. Update `source-pins.json` on the protected `main` branch with the reviewed full SHA of FunHub and its pinned TFTC dependency.
2. Set the public repository's `POCKET_SOURCE_DEPLOY_KEY` Actions secret to the private half of the read-only deploy key installed on PocketFlutter/Pocket.
3. From a trusted local checkout with GitHub CLI authenticated, run `python3 snapshots.py dispatch`. The login needs read access to the two Lovappen source repositories and permission to set secrets and dispatch the public workflow. An optional `FUNHUB_SNAPSHOT_READ_TOKEN` environment variable can provide a separate fine-grained token limited to **Contents: read** on the two private source repositories.

The dispatcher reads the pins from public `main`, requests two signed download redirects from the GitHub API, privately sets the corresponding Actions secrets, and triggers the workflow. Source-read credentials stay on the maintainer's machine. The URLs are valid for approximately five minutes. Rerun the dispatcher if a job ever queues past expiry. A new dispatch replaces the old snapshots, so use one dispatch at a time.

Each runner verifies the HTTPS download host and pinned URL path before downloading, then checks the archive's repository directory and commit prefix before extraction. The workflow limits public build output to fixed phase names, status, exit codes and aggregate Maven results. Source, command logs and build files stay in the disposable runner workspace. The workflow has no PR trigger, artifact upload, or cache.
