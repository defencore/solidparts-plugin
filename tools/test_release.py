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
                    "id": "solidparts", "version": "1.0.0", "updates": {"github": "owner/plugin"}
                }))
            digest = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
            asset = {"name": archive.name, "state": "uploaded", "digest": digest}
            helper = archive.with_name("solidparts-sync.pyz")
            helper.write_bytes(b"Test client")
            client = dict(asset, name=helper.name, digest="sha256:" + hashlib.sha256(helper.read_bytes()).hexdigest())
            draft = record("v1.0.0", id=1, assets=[asset, client], draft=True)
            initial = [{"object": {"sha": "sha"}}, [], [], {"id": 1}]
            with patch.object(release, "ARCHIVE", archive), patch("builtins.print"):
                api.side_effect = initial + [dict(draft, assets=[])]
                with self.assertRaises(RuntimeError):
                    release.publish("1.0.0", "marker")
                self.assertEqual(api.call_args.kwargs, {})
                upload.reset_mock()
                api.side_effect = initial + [draft, dict(draft, draft=False, html_url="url")]
                release.publish("1.0.0", "marker")
                upload.assert_called_once()
                api.assert_called_with("releases/1", method="PATCH", data={"draft": False, "make_latest": "true"})

    @patch.dict(os.environ, GITHUB_REF="refs/pull/1/merge", GITHUB_EVENT_NAME="pull_request")
    def test_pull_request_cannot_publish(self):
        with self.assertRaises(RuntimeError):
            release.main("publish")
