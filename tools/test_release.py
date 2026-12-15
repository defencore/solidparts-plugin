import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import release


def record(tag, **overrides):
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "notes\nold", **overrides}


class ReleaseTests(unittest.TestCase):
    def test_workshop_listing_and_cover(self):
        from PIL import Image

        listing = json.loads(release.WORKSHOP.read_bytes())
        self.assertEqual(listing["schema"], 1)
        self.assertEqual(listing["licence"], "SolidCraft-Personal-Use")
        self.assertRegex(listing["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(set(listing["permissions"]), {"files:read", "commands:file", "settings"})
        self.assertTrue(4 <= len(listing["summary"]) <= 160)
        readme = Path(listing["description"]).read_text(encoding="utf-8")
        package, cover, *screenshots = listing["files"]
        self.assertEqual(package, {"asset": "solidparts.zip", "role": "package"})
        self.assertGreaterEqual(len(screenshots), 2)
        seen = set()
        for entry in [cover, *screenshots]:
            self.assertEqual(entry["role"], "image")
            path = Path(entry["path"])
            self.assertLess(path.stat().st_size, 10_000_000)
            digest = hashlib.sha256(path.read_bytes()).digest()
            self.assertNotIn(digest, seen)
            seen.add(digest)
            with Image.open(path) as image:
                self.assertEqual(image.format, "PNG")
                if entry == cover:
                    self.assertEqual(image.width * 3, image.height * 4)
                else:
                    self.assertIn(f"]({path.as_posix()})", readme)
                image.verify()

    @patch("release.github")
    def test_workshop_tracks_the_tag_without_overwriting_a_newer_main(self, api):
        listing = json.loads(release.WORKSHOP.read_bytes())
        plugin = {"id": "solidparts", "name": "SolidParts", "min_host_version": "0.63.0",
                  "version": listing["version"]}
        self.assertEqual(release.workshop_commit("head", "tree", plugin), ("head", "tree"))
        with self.assertRaises(RuntimeError):
            release.workshop_commit("head", "tree", dict(plugin, min_host_version="0.99.0"))
        api.assert_not_called()
        api.side_effect = [{"sha": "newtree"}, {"sha": "newhead"}, {}]
        new = dict(plugin, version="9.9.9")
        self.assertEqual(release.workshop_commit("head", "tree", new), ("newhead", "newtree"))
        tree, commit, ref = api.call_args_list
        self.assertEqual(tree.kwargs["data"]["base_tree"], "tree")
        change, = tree.kwargs["data"]["tree"]
        self.assertEqual(change["path"], "solidcraft-workshop.json")
        self.assertEqual(json.loads(change["content"]), dict(listing, version=new["version"]))
        self.assertEqual(commit.kwargs["data"]["parents"], ["head"])
        self.assertEqual(ref.args[0], "git/refs/heads/main")
        self.assertEqual(ref.kwargs["data"], {"sha": "newhead", "force": False})

    def test_new_repository(self):
        self.assertEqual(release.next_version([], [], "new"), "1.0.0")

    def test_changed_inputs_bump_the_highest_stable_version(self):
        releases = [record("v1.0.9"), record("1.0.10"), record("v2.0.0", prerelease=True)]
        self.assertEqual(release.next_version(releases, [], "new"), "1.0.11")
        self.assertEqual(release.next_version(releases, [], "old"), "")
        self.assertEqual(release.next_version(releases, [], "old", force=True), "1.0.11")

    def test_occupied_tags_are_never_reused(self):
        releases = [record("v1.2.0"), record("v1.2.1", draft=True)]
        self.assertEqual(release.next_version(releases, ["v1.2.2"], "new"), "1.2.3")

    def test_only_the_verified_package_and_sync_client_can_be_published(self):
        asset = {"name": "solidparts.zip", "state": "uploaded", "digest": "sha256:abc"}
        helper = dict(asset, name="solidparts-sync.pyz", digest="sha256:def")
        digests = {"solidparts.zip": "abc", "solidparts-sync.pyz": "def"}
        release.verify(record("v1.0.0", assets=[helper, asset]), "1.0.0", digests)
        for assets in [[], [asset], [asset, asset], [helper, dict(asset, digest=None)], [asset, dict(helper, digest="sha256:x")]]:
            with self.subTest(assets=assets), self.assertRaises(RuntimeError):
                release.verify(record("v1.0.0", assets=assets), "1.0.0", digests)

    @patch.dict(os.environ, GITHUB_REPOSITORY="owner/plugin", GITHUB_SHA="sha", FORCE="false")
    @patch("release.subprocess.run")
    @patch("release.github")
    def test_draft_promotion_requires_a_verified_upload(self, api, upload):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder, "solidparts.zip")
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("plugin.json", json.dumps({
                    "id": "solidparts", "name": "SolidParts", "min_host_version": "0.63.0",
                    "version": "1.0.0", "updates": {"github": "owner/plugin"}
                }))
            digest = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
            asset = {"name": archive.name, "state": "uploaded", "digest": digest}
            helper = archive.with_name("solidparts-sync.pyz")
            helper.write_bytes(b"Test client")
            client = dict(asset, name=helper.name, digest="sha256:" + hashlib.sha256(helper.read_bytes()).hexdigest())
            draft = record("v1.0.0", id=1, assets=[asset, client], draft=True)
            initial = [{"object": {"sha": "sha"}}, [], [], {"sha": "newtree"}, {"sha": "newhead"}, {}, {"id": 1}]
            with patch.object(release, "ARCHIVE", archive), patch("builtins.print"):
                api.side_effect = initial + [dict(draft, assets=[])]
                with self.assertRaises(RuntimeError):
                    release.publish("1.0.0", "tree", "catalog")
                self.assertEqual(api.call_args.kwargs, {})
                upload.reset_mock()
                api.side_effect = initial + [draft, dict(draft, draft=False, html_url="url")]
                release.publish("1.0.0", "tree", "catalog")
                draft_data = api.call_args_list[-3].kwargs["data"]
                self.assertEqual(draft_data["target_commitish"], "newhead")
                self.assertIn(release.release_marker("newtree", "catalog"), draft_data["body"])
                upload.assert_called_once()
                api.assert_called_with("releases/1", method="PATCH", data={"draft": False, "make_latest": "true"})

    @patch.dict(os.environ, GITHUB_REF="refs/pull/1/merge", GITHUB_EVENT_NAME="pull_request")
    def test_pull_request_cannot_publish(self):
        with self.assertRaises(RuntimeError):
            release.main("publish")
