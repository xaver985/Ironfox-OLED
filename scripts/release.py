"""Resolve one IronFox release for local builds or GitHub Actions."""

import argparse
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

RELEASES = "https://gitlab.com/api/v4/projects/ironfox-oss%2FIronFox/releases?per_page=1"
SIGNED_APK = "patched_signed.apk"


def latest_release():
    with urlopen(RELEASES, timeout=30) as response:
        releases = json.load(response)
    if not isinstance(releases, list) or not releases or not isinstance(releases[0], dict):
        raise ValueError("No IronFox release in the GitLab response")
    release = releases[0]
    tag = release.get("tag_name")
    if release.get("upcoming_release") or not isinstance(tag, str) or not re.fullmatch(
        r"v?[0-9]+(?:\.[0-9]+)+", tag
    ):
        raise ValueError(f"Expected a published IronFox version, got {tag!r}")
    return tag.removeprefix("v"), release


def apk_url(release, version, arch):
    filename = f"ironfox-{version}-{arch}.apk"
    links = [link for link in release["assets"]["links"] if link["name"] == filename]
    if len(links) != 1:
        raise ValueError(f"Expected exactly one {filename}, found {len(links)}")
    url = links[0].get("url")
    if url != f"https://releases.ironfoxoss.org/ironfox/releases/{version}/{arch}/{filename}":
        raise ValueError(f"Unexpected IronFox download URL for {filename}")
    return url


def github_release(version):
    repo = os.environ["GITHUB_REPOSITORY"]
    request = Request(
        f"https://api.github.com/repos/{repo}/releases/tags/{version}",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            release = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    if not isinstance(release, dict) or release.get("tag_name") != version:
        raise ValueError("GitHub returned a different release tag")
    for flag in ("draft", "immutable"):
        if flag in release and not isinstance(release[flag], bool):
            raise ValueError(f"Invalid GitHub release flag: {flag}")
    return release


def already_published(release):
    # A failed upload may leave a same-name starter. Only replace known failures,
    # never infer permission to overwrite an APK from a malformed response.
    assets = release.get("assets")
    if not isinstance(assets, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]
        for item in assets
    ):
        raise ValueError("Invalid GitHub release assets")
    matches = [item for item in assets if item["name"] == SIGNED_APK]
    if not matches:
        return False
    if len(matches) != 1:
        raise ValueError(f"Multiple GitHub assets named {SIGNED_APK}")
    state, size = matches[0].get("state"), matches[0].get("size")
    if state not in ("starter", "open", "uploaded") or type(size) is not int or size < 0:
        raise ValueError(f"Invalid GitHub upload metadata for {SIGNED_APK}")
    return not release.get("draft") and state == "uploaded" and size > 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch", nargs="?", default="arm64-v8a")
    parser.add_argument("--github", action="store_true", help="check GitHub and write step outputs")
    args = parser.parse_args(argv)
    version, release = latest_release()
    if not args.github:
        print(version, apk_url(release, version, args.arch))
        return

    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"version={version}", file=output)
        existing = github_release(version)
        if existing is not None and already_published(existing):
            print(f"IronFox {version} has a complete {SIGNED_APK}, skipping build")
            print("should_build=false", file=output)
            return

        if existing is not None and existing.get("immutable"):
            raise ValueError(f"Cannot repair immutable GitHub release {version}")
        url = apk_url(release, version, args.arch)
        if existing is None:
            # Upstream downloads, signatures and checksums do not apply to the patched APK.
            notes = re.split(
                r"^## (?:Downloads|App Verification|Checksums|SHA512sums)\b",
                release.get("description") or "", maxsplit=1, flags=re.MULTILINE,
            )[0].rstrip().removesuffix("---").rstrip()
            Path("release-notes.md").write_text(notes + "\n", encoding="utf-8")
            print("notes_path=release-notes.md", file=output)
        else:
            print(f"Repairing missing or incomplete {SIGNED_APK} for IronFox {version}")
        print(f"apk_url={url}", file=output)
        print("should_build=true", file=output)
        print(f"Building IronFox {version} for {args.arch}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Release check failed: {error}") from error
