#!/usr/bin/env python3
"""Dispatch Guangzhou TEST and read its maintainer-published verdict."""

import argparse
import json
import os
import re
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from snapshots import CI_REPO, SOURCES, NoRedirect, SnapshotError, gh, pin_for, request_url

WORKFLOW = "guangzhou-test.yml"
SECRET = "GZ_FUNHUB_SOURCE_SNAPSHOT_URL"
MAINTAINER = "LincolnTryJoy"
PUBLIC_COMMIT = re.compile("[0-9a-f]{40}")
RUN_NUMBER = re.compile("[1-9][0-9]*")


def dispatch():
    public_sha = gh("api", f"repos/{CI_REPO}/commits/main", "--jq", ".sha").strip()
    if not PUBLIC_COMMIT.fullmatch(public_sha):
        raise SnapshotError("Invalid public main commit.")
    pins = json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{CI_REPO}/contents/source-pins.json?ref={public_sha}"))
    token = os.environ.pop("FUNHUB_SNAPSHOT_READ_TOKEN", "") or gh("auth", "token", "--hostname", "github.com").strip()
    if not token:
        raise SnapshotError("GitHub CLI login is required to request the FunHub snapshot.")
    repository, _ = SOURCES["funhub"]
    location = request_url(repository, pin_for(pins, "funhub"), token)
    nonce = uuid.uuid4().hex
    gh("secret", "set", SECRET, "--repo", CI_REPO, data=location)
    gh("workflow", "run", WORKFLOW, "--repo", CI_REPO, "--ref", "main", "--raw-field", f"dispatch_id={nonce}")
    for _ in range(30):
        runs = json.loads(gh("run", "list", "--repo", CI_REPO, "--workflow", WORKFLOW, "--branch", "main",
                             "--event", "workflow_dispatch", "--limit", "15",
                             "--json", "databaseId,displayTitle,headSha"))
        for run in runs:
            if run["displayTitle"] == f"FunHub Guangzhou TEST {nonce}":
                if run["headSha"] != public_sha:
                    raise SnapshotError("Main moved during the dispatch. Reissue the snapshot against the new commit.")
                print(f"Public workflow commit: {public_sha}")
                print(f"Public run: https://github.com/{CI_REPO}/actions/runs/{run['databaseId']}")
                return
        time.sleep(2)
    raise SnapshotError("The workflow was dispatched but its run ID was not found yet.")


def await_status():
    sha, run_id, attempt = (os.environ[key] for key in ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not PUBLIC_COMMIT.fullmatch(sha) or not RUN_NUMBER.fullmatch(run_id) or not RUN_NUMBER.fullmatch(attempt):
        raise SnapshotError("Invalid public workflow runtime identifiers.")
    context = f"funhub-gz-test/{run_id}/{attempt}"
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise SnapshotError("GitHub status-read token is unavailable.")
    request = Request(f"https://api.github.com/repos/{CI_REPO}/commits/{sha}/statuses?per_page=100", headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    opener = build_opener(NoRedirect)
    deadline = time.monotonic() + 90 * 60
    print("Waiting for the Guangzhou TEST executor verdict.", flush=True)
    first_read = True
    while time.monotonic() < deadline:
        try:
            with opener.open(request, timeout=20) as response:
                statuses = json.load(response)
        except HTTPError as error:
            rate_limited = error.code == 429 or (error.code == 403 and
                           (error.headers.get("Retry-After") or error.headers.get("X-RateLimit-Remaining") == "0"))
            if not rate_limited and error.code < 500:
                raise SnapshotError(f"Public commit status read rejected (HTTP {error.code}).") from None
            time.sleep(30)
            continue
        except URLError:
            time.sleep(30)
            continue
        if first_read:
            print("Public commit status read: passed", flush=True)
            first_read = False
        for status in statuses:
            if status.get("context") != context or (status.get("creator") or {}).get("login") != MAINTAINER:
                continue
            if status.get("state") == "success":
                print("Guangzhou TEST executor verdict: passed")
                return
            if status.get("state") in {"failure", "error"}:
                raise SnapshotError("Guangzhou TEST executor verdict: failed.")
            break
        time.sleep(30)
    raise SnapshotError("Timed out waiting for the Guangzhou TEST executor verdict.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("dispatch", "await-status"))
    args = parser.parse_args()
    try:
        dispatch() if args.command == "dispatch" else await_status()
    except SnapshotError as error:
        raise SystemExit(str(error)) from None
    except (OSError, ValueError, KeyError):
        raise SystemExit("Guangzhou TEST control failed.") from None


if __name__ == "__main__":
    main()
