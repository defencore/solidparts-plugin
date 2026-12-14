"""Plan stable updates and verify the exact archive GitHub will serve to SolidCraft."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

from catalog import SITE_URL


ARCHIVE = Path("dist/solidparts.zip")


def next_version(releases, tags, marker, force=False):
    """Compare the last published version, reserving abandoned drafts and existing tags."""
    taken = set(tags)
    stable = {}
    for release in releases:
        tag = release["tag_name"]
        taken.add(tag)
        if release["draft"] or release["prerelease"]:
            continue
        match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
        if match:
            stable[tuple(map(int, match.groups()))] = release.get("body") or ""
    if stable:
        latest = max(stable)
        if marker in stable[latest] and not force:
            return ""
        major, minor, patch = latest
        patch += 1
    else:
        major, minor, patch = 1, 0, 0
    while f"v{major}.{minor}.{patch}" in taken:
        patch += 1
    return f"{major}.{minor}.{patch}"


def github(endpoint, *, method="GET", data=None, pages=False):
    args = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{endpoint}", "-X", method]
    if pages:
        args.extend(["--paginate", "--slurp"])
    if data is not None:
        args.extend(["--input", "-"])
    response = json.loads(subprocess.check_output(
        args, text=True, input=json.dumps(data) if data is not None else None
    ))
    return [item for page in response for item in page] if pages else response


def plan(marker):
    releases = github("releases?per_page=100", pages=True)
    tags = github("tags?per_page=100", pages=True)
    return next_version(releases, [tag["name"] for tag in tags], marker, os.getenv("FORCE") == "true")


def verify(release, version, digest):
    assets = release["assets"]
    if (release["tag_name"] != f"v{version}" or release["prerelease"] or len(assets) != 1
            or assets[0]["name"] != ARCHIVE.name or assets[0]["state"] != "uploaded"
            or assets[0].get("digest") != f"sha256:{digest}"):
        raise RuntimeError("The GitHub release does not match the tested SolidCraft package")


def publish(version, marker):
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    if github("git/ref/heads/main")["object"]["sha"] != sha:
        print("A newer commit is on main. Skipping this build.")
        return
    # Recheck with the digest of the catalog actually packaged by the build job.
    candidate = plan(marker)
    if not candidate:
        print("This catalog and source have already been published.")
        return
    if version != candidate:
        raise RuntimeError("Release history changed during the build. Rerun the workflow.")
    with zipfile.ZipFile(ARCHIVE) as archive:
        manifest = json.loads(archive.read("plugin.json"))
    if (manifest["id"] != "solidparts" or manifest["version"] != version
            or manifest["updates"]["github"] != repo):
        raise RuntimeError("Unexpected plugin identity, version or update repository")
    digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    tag = f"v{version}"
    draft = github("releases", method="POST", data={
        "tag_name": tag, "target_commitish": sha, "name": f"SolidParts {version}",
        "draft": True, "prerelease": False,
        "body": (
            "In SolidCraft, open **Settings → Plugins → Install Plugin from URL** "
            f"and enter `https://github.com/{repo}`.\n\n"
            f"Browse the [SolidParts catalog]({SITE_URL}).\n\n"
            f"**{ARCHIVE.name}** SHA-256 `{digest}`\n\n{marker}"
        ),
    })
    subprocess.run(["gh", "release", "upload", tag, str(ARCHIVE), "--repo", repo], check=True)
    endpoint = f"releases/{draft['id']}"
    verify(github(endpoint), version, digest)
    published = github(endpoint, method="PATCH", data={"draft": False, "make_latest": "true"})
    verify(published, version, digest)
    if published["draft"]:
        raise RuntimeError("GitHub did not publish the draft")
    print(published["html_url"])


def main(action):
    if os.environ["GITHUB_REF"] != "refs/heads/main" or os.environ["GITHUB_EVENT_NAME"] == "pull_request":
        if action != "plan":
            raise RuntimeError("Only main can publish releases")
        print("version=1.0.0")
        return
    catalog = Path("build/catalog.sha256").read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", catalog):
        raise ValueError("Invalid catalog digest")
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
    marker = f"<!-- solidparts tree={tree} catalog={catalog} -->"
    if action == "plan":
        print(f"version={plan(marker)}")
    elif action == "publish":
        publish(os.environ["VERSION"], marker)
    else:
        raise ValueError(action)


if __name__ == "__main__":
    main(sys.argv[1])
