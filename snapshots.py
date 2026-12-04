#!/usr/bin/env python3
"""Issue narrowly scoped source snapshots locally and verify them in CI."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CI_REPO = "Lovappen/FunHub-public-ci"
SOURCES = {
    "funhub": ("Lovappen/FunHubMono", "FUNHUB_SOURCE_SNAPSHOT_URL"),
    "tftc": ("Lovappen/pocket-tftc", "TFTC_SOURCE_SNAPSHOT_URL"),
}


class SnapshotError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def pin_for(pins, source):
    pin = pins.get(source)
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise SnapshotError("Source pin must be a full commit SHA.")
    return pin


def validate_url(url, repository, pin):
    if not url or any(ord(char) < 33 or ord(char) == 127 for char in url):
        raise SnapshotError("Source snapshot URL is missing or malformed.")
    parsed = urlsplit(url)
    accepted_paths = {f"/{repository}/{mode}/{pin}".lower()
                      for mode in ("legacy.tar.gz", "tar.gz")}
    if (parsed.scheme != "https" or parsed.netloc != "codeload.github.com"
            or parsed.path.lower() not in accepted_paths or parsed.fragment):
        raise SnapshotError("Source snapshot URL does not match the pinned repository and SHA.")


def request_url(repository, pin, token):
    request = Request(f"https://api.github.com/repos/{repository}/tarball/{pin}", headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with build_opener(NoRedirect).open(request, timeout=20):
            raise SnapshotError("Snapshot API did not return a redirect.")
    except HTTPError as error:
        if error.code != 302:
            raise SnapshotError(f"Snapshot API rejected the request (HTTP {error.code}).") from None
        location = error.headers.get("Location", "")
    validate_url(location, repository, pin)
    return location


def gh(*args, data=None):
    result = subprocess.run(["gh", *args], input=data, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise SnapshotError(f"GitHub CLI operation failed (exit {result.returncode}).")
    return result.stdout


def dispatch():
    pins = json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{CI_REPO}/contents/source-pins.json?ref=main"))
    token = os.environ.pop("FUNHUB_SNAPSHOT_READ_TOKEN", "") or gh("auth", "token", "--hostname", "github.com").strip()
    if not token:
        raise SnapshotError("GitHub CLI login is required to request snapshots.")
    locations = {
        secret: request_url(repository, pin_for(pins, source), token)
        for source, (repository, secret) in SOURCES.items()
    }
    for secret, location in locations.items():
        gh("secret", "set", secret, "--repo", CI_REPO, data=location)
    gh("workflow", "run", "verify.yml", "--repo", CI_REPO, "--ref", "main")
    print("Issued two temporary source snapshots and dispatched verification.")


def extract(source, dest):
    pins = json.loads(Path(__file__).with_name("source-pins.json").read_text())
    repository, secret = SOURCES[source]
    pin = pin_for(pins, source)
    url = os.environ.pop(secret, "")
    validate_url(url, repository, pin)
    names = repository.replace("/", "-").lower()
    root_pattern = re.compile(rf"{re.escape(names)}-([a-f0-9]{{7,40}})")
    dest.mkdir()
    with tempfile.TemporaryFile() as archive:
        with build_opener(NoRedirect).open(url, timeout=90) as response:
            if response.status != 200:
                raise SnapshotError("Source snapshot did not return HTTP 200.")
            shutil.copyfileobj(response, archive)
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:gz") as tar:
            members = tar.getmembers()
            if not members:
                raise SnapshotError("Source snapshot archive is empty.")
            root = PurePosixPath(members[0].name).parts[0]
            match = root_pattern.fullmatch(root.lower())
            if not match or not pin.startswith(match.group(1)):
                raise SnapshotError("Source snapshot root does not match the pinned commit.")
            for member in members:
                path = PurePosixPath(member.name)
                if not path.parts or path.parts[0] != root or ".." in path.parts:
                    raise SnapshotError("Source snapshot contains an invalid entry path.")
                if member.islnk():
                    raise SnapshotError("Source snapshot contains an unsupported hard link.")
                if len(path.parts) == 1:
                    if not member.isdir():
                        raise SnapshotError("Source snapshot root is not a directory.")
                    continue
                member.name = str(PurePosixPath(*path.parts[1:]))
                tar.extract(member, dest, filter="data")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("dispatch")
    extraction = commands.add_parser("extract")
    extraction.add_argument("source", choices=SOURCES)
    extraction.add_argument("dest", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "dispatch":
            dispatch()
        else:
            extract(args.source, args.dest)
    except HTTPError as error:
        parser.exit(1, f"Source snapshot request failed (HTTP {error.code}).\n")
    except SnapshotError as error:
        parser.exit(1, f"{error}\n")
    except ValueError:
        parser.exit(1, "Source snapshot input is invalid.\n")
    except (OSError, URLError, tarfile.TarError):
        parser.exit(1, "Source snapshot could not be downloaded, written, or extracted.\n")


if __name__ == "__main__":
    main()
