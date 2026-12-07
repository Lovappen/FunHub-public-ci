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
LANE_SOURCES = {
    "all": ("funhub", "tftc"),
    "server": ("funhub",),
    "guest": ("funhub",),
    "host": ("funhub", "tftc"),
}


PINS_FILENAME_PATTERN = re.compile(r"source-pins(-[a-z0-9]+)?\.json")
SECRET_PREFIX_PATTERN = re.compile(r"[A-Z0-9_]*")


class SnapshotError(ValueError):
    pass


def validate_pins_filename(pins_file):
    if not isinstance(pins_file, str) or not PINS_FILENAME_PATTERN.fullmatch(pins_file):
        raise SnapshotError("Source pins filename is invalid.")
    return pins_file


def validate_secret_prefix(secret_prefix):
    if not isinstance(secret_prefix, str) or not SECRET_PREFIX_PATTERN.fullmatch(secret_prefix):
        raise SnapshotError("Secret prefix is invalid.")
    return secret_prefix


def validate_lane(lane, workflow):
    if lane not in LANE_SOURCES:
        raise SnapshotError("Verification lane is invalid.")
    if lane != "all" and workflow != "verify.yml":
        raise SnapshotError("Single-lane selection is only supported for verify.yml.")
    return lane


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


def dispatch(pins_file="source-pins.json", workflow="verify.yml", secret_prefix="", lane="all"):
    pins_file = validate_pins_filename(pins_file)
    secret_prefix = validate_secret_prefix(secret_prefix)
    lane = validate_lane(lane, workflow)
    pins = json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{CI_REPO}/contents/{pins_file}?ref=main"))
    token = os.environ.pop("FUNHUB_SNAPSHOT_READ_TOKEN", "") or gh("auth", "token", "--hostname", "github.com").strip()
    if not token:
        raise SnapshotError("GitHub CLI login is required to request snapshots.")
    selected_sources = LANE_SOURCES[lane]
    locations = {
        f"{secret_prefix}{SOURCES[source][1]}": request_url(SOURCES[source][0], pin_for(pins, source), token)
        for source in selected_sources
    }
    for secret, location in locations.items():
        gh("secret", "set", secret, "--repo", CI_REPO, data=location)
    run_args = ["workflow", "run", workflow, "--repo", CI_REPO, "--ref", "main"]
    if lane != "all":
        run_args.extend(["-f", f"lane={lane}"])
    gh(*run_args)
    count_word = "one temporary source snapshot" if len(locations) == 1 else "two temporary source snapshots"
    lane_label = f"{lane} verification" if lane != "all" else "verification"
    print(f"Issued {count_word} and dispatched {lane_label}.")


def extract(source, dest, pins_file="source-pins.json", secret_prefix=""):
    pins_file = validate_pins_filename(pins_file)
    secret_prefix = validate_secret_prefix(secret_prefix)
    pins = json.loads(Path(__file__).with_name(pins_file).read_text())
    repository, secret = SOURCES[source]
    pin = pin_for(pins, source)
    url = os.environ.pop(f"{secret_prefix}{secret}", "")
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


def main(argv=None):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    dispatcher = commands.add_parser("dispatch")
    dispatcher.add_argument("--pins", default="source-pins.json")
    dispatcher.add_argument("--workflow", default="verify.yml")
    dispatcher.add_argument("--secret-prefix", default="")
    dispatcher.add_argument("--lane", choices=tuple(LANE_SOURCES), default="all")
    extraction = commands.add_parser("extract")
    extraction.add_argument("--pins", default="source-pins.json")
    extraction.add_argument("--secret-prefix", default="")
    extraction.add_argument("source", choices=SOURCES)
    extraction.add_argument("dest", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "dispatch":
            dispatch(
                pins_file=args.pins,
                workflow=args.workflow,
                secret_prefix=args.secret_prefix,
                lane=args.lane,
            )
        else:
            extract(args.source, args.dest, pins_file=args.pins, secret_prefix=args.secret_prefix)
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
