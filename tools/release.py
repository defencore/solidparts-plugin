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
WORKSHOP = Path("solidcraft-workshop.json")


def release_marker(tree, catalog):
    return f"<!-- solidparts tree={tree} catalog={catalog} -->"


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


def verify(release, version, digests):
    assets = release["assets"]
    if (release["tag_name"] != f"v{version}" or release["prerelease"]
            or len(assets) != len(digests)
            or {asset["name"] for asset in assets} != set(digests)
            or any(a["state"] != "uploaded" or a.get("digest") != "sha256:" + digests[a["name"]]
                   for a in assets)):
        raise RuntimeError("The GitHub release does not match the tested SolidParts package and sync client")


def workshop_commit(sha, tree, plugin):
    """Keep the default branch and the release tag on the same Workshop manifest."""
    listing = json.loads(WORKSHOP.read_bytes())
    packages = [f for f in listing["files"] if f["role"] == "package"]
    if (listing["kind"] != "plugin" or listing["id"] != plugin["id"]
            or listing["name"] != plugin["name"]
            or listing["min_app_version"] != plugin["min_host_version"]
            or packages != [{"asset": ARCHIVE.name, "role": "package"}]):
        raise RuntimeError("The Workshop listing does not match the tested plugin")
    version = plugin["version"]
    if listing["version"] == version:
        return sha, tree

    # Scheduled catalog updates also get a new release. Write only the version,
    # using the tested commit as the parent so a concurrent push cannot be lost.
    listing["version"] = version
    content = json.dumps(listing, ensure_ascii=False, indent=2) + "\n"
    tree = github("git/trees", method="POST", data={
        "base_tree": tree, "tree": [{"path": WORKSHOP.name, "mode": "100644",
                                    "type": "blob", "content": content}],
    })["sha"]
    sha = github("git/commits", method="POST", data={
        "message": f"Update SolidParts Workshop listing to {version}",
        "tree": tree, "parents": [sha],
    })["sha"]
    github("git/refs/heads/main", method="PATCH", data={"sha": sha, "force": False})
    return sha, tree


def publish(version, tree, catalog):
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    if github("git/ref/heads/main")["object"]["sha"] != sha:
        print("A newer commit is on main. Skipping this build.")
        return
    # Recheck with the digest of the catalog actually packaged by the build job.
    candidate = plan(release_marker(tree, catalog))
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
    files = [ARCHIVE, ARCHIVE.with_name("solidparts-sync.pyz")]
    digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    sha, tree = workshop_commit(sha, tree, manifest)
    marker = release_marker(tree, catalog)
    tag = f"v{version}"
    draft = github("releases", method="POST", data={
        "tag_name": tag, "target_commitish": sha, "name": f"SolidParts {version}",
        "draft": True, "prerelease": False,
        "body": (
            "In SolidCraft, open **Settings → Plugins → Install Plugin from URL** "
            f"and enter `https://github.com/{repo}`.\n\n"
            f"Browse the [SolidParts catalog]({SITE_URL}).\n\n"
            f"[Match dimensions](https://github.com/{repo}/blob/{tag}/README.md#select-by-dimensions) "
            "with `solidparts.match`. Use `solidparts.engineering` to review bills of materials, "
            "order references and nominal robot poses before insertion. "
            "If upgrading from 1.0.5 or earlier, update the optional Sync client too.\n\n"
            f"[Connect an MCP agent](https://github.com/{repo}/blob/{tag}/README.md#mcp-and-scripting) "
            "to search for parts and mechanisms, inspect allowed values and adjust an inserted component. "
            "Use `solidparts.instances` to find saved components inserted with version 1.0.4 or later.\n\n"
            f"[Drive a mechanism](https://github.com/{repo}/blob/{tag}/README.md#drive-a-mechanism) "
            "with native joints and motion links. Reinsert assemblies created before 1.0.5 "
            "in Parametric mode to make their placements follow dimension changes.\n\n"
            f"Choose **SolidParts** in Model → Plugins, then click **Category** or **Part** for pictures. "
            f"For [hourly catalog sync](https://github.com/{repo}#catalog-updates), "
            "grant read access to a dedicated SolidParts folder and use the optional sync client.\n\n"
            + "".join(f"**{name}** SHA-256 `{digest}`\n\n" for name, digest in digests.items()) + marker
        ),
    })
    subprocess.run(["gh", "release", "upload", tag, *map(str, files), "--repo", repo], check=True)
    endpoint = f"releases/{draft['id']}"
    verify(github(endpoint), version, digests)
    published = github(endpoint, method="PATCH", data={"draft": False, "make_latest": "true"})
    verify(published, version, digests)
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
    if action == "plan":
        print(f"version={plan(release_marker(tree, catalog))}")
    elif action == "publish":
        publish(os.environ["VERSION"], tree, catalog)
    else:
        raise ValueError(action)


if __name__ == "__main__":
    main(sys.argv[1])
