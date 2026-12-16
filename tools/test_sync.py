"""Exercise catalog updates against a local site and a simulated approved plugin."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

import catalog
import sync


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.site, self.folder, self.plugins = root / "site", root / "catalog", root / "plugins"
        self.store = self.folder / "v2"
        self.index = self.site / catalog.INDEX
        models = self.site / "data/pin"
        models.mkdir(parents=True)
        variants = [{"id": size, "options": {"Length": size}, "specs": {}, "seat": {},
                     "model": f"data/pin/{size}.sc", "seatModel": "data/pin/tool.sc"}
                    for size in ("short", "long")]
        variants[0]["kitModel"] = "data/pin/kit.sc"
        self.index.write_text(json.dumps({
            "groups": [{"id": "parts", "parent": "", "name": "Parts"}],
            "items": [{"name": "Pin", "id": "pin", "group": "parts", "standard": "ISO 2340",
                       "source": "Purchased", "description": "Clevis pin", "keywords": ["clevis"],
                       "image": "data/pin/render.webp", "variants": variants}],
        }))
        for key in ("short", "long", "kit", "tool"):
            with zipfile.ZipFile(models / f"{key}.sc", "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("container.json", '{"format":"solidcraft-container/1"}')
                archive.writestr("document.json", json.dumps({
                    "format": "solidcraft/90", "features": [{"name": key}]}))

        self.grant = {"id": "solidparts", "status": "current", "package_hash": "a" * 64,
                      "folders": [{"name": "catalog", "folder": str(self.folder), "read": True}]}
        self.active = ""
        self.refreshes = []
        self.options = dict(cli="test-cli", plugins_dir=self.plugins, site=self.site)
        for mock in (patch.object(subprocess, "run", side_effect=self.execute),
                     patch.object(catalog, "download", side_effect=AssertionError("Network access"))):
            mock.start()
            self.addCleanup(mock.stop)

    def execute(self, args, *, env, **kwargs):
        self.assertEqual(args[:-2], ["test-cli", "--plugins-dir", str(self.plugins),
                                     "--keep-plugin-approvals", "exec"])
        self.assertEqual(env["SOLIDCRAFT_NO_DOWNLOAD"], "1")
        self.assertNotIn("SOLIDCRAFT_CLI", env)
        command, params = args[-2], json.loads(args[-1])
        if command == "plugin.grants":
            response = {"grants": [self.grant]}
        elif command == "plugin.tools":
            self.assertEqual(params, {"name": "solidparts.refresh"})
            response = {"tools": [{"name": "solidparts.refresh", "approval": "a" * 64}]}
        else:
            self.assertEqual(command, "plugin.run")
            self.assertEqual(params["approval"], "a" * 64)
            self.assertEqual(params["path"], str(self.plugins / "solidparts"))
            if params["entry"] == "refresh":
                revision = params["params"]["revision"]
                if revision:
                    folder = self.store / revision
                    for name in ("menu.json", "search.json", "parts-pin.json"):
                        self.assertTrue(json.loads((folder / name).read_bytes()))
                    self.assertEqual(len(list((folder / "objects").iterdir())), 4)
                self.refreshes.append(revision)
                self.active = revision
            else:
                self.assertEqual(params["entry"], "status")
            response = {"result": {"revision": self.active}}
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(response), stderr="")

    def test_sync_once_per_revision_and_disable(self):
        digest = hashlib.sha256(self.index.read_bytes()).hexdigest()
        with patch.object(catalog, "read", wraps=catalog.read) as read:
            self.assertEqual(sync.sync(self.folder, **self.options), digest)
            self.assertCountEqual([c.args[1] for c in read.call_args_list], [
                catalog.INDEX, catalog.INDEX, "data/pin/short.sc", "data/pin/long.sc",
                "data/pin/kit.sc", "data/pin/tool.sc"])
            read.reset_mock()
            self.assertEqual(sync.sync(self.folder, **self.options), digest)
            read.assert_called_once_with(self.site, catalog.INDEX, 16 * catalog.MIB)
        self.index.write_bytes(self.index.read_bytes() + b" ")
        second = sync.sync(self.folder, **self.options)
        self.assertNotEqual(digest, second)
        self.index.unlink()
        self.assertEqual(sync.sync(self.folder, disable=True, **self.options), "")
        self.assertEqual(self.refreshes, [digest, second, ""])
        self.assertCountEqual([p.name for p in self.store.iterdir()], [digest, second])

    def test_matching_bundled_snapshot_needs_no_download(self):
        digest = hashlib.sha256(self.index.read_bytes()).hexdigest()
        with patch.object(sync, "approved_plugin", return_value=lambda entry: {"revision": "", "bundled": digest}), \
                patch.object(sync, "download_models", side_effect=AssertionError("Already bundled")):
            self.assertEqual(sync.sync(self.folder, **self.options), digest)
        self.assertFalse(self.store.exists())

    def publish_fingerprints(self):
        index = json.loads(self.index.read_bytes())
        for variant in index["items"][0]["variants"]:
            archive = (self.site / variant["model"]).read_bytes()
            digest = hashlib.sha256(b"obj-v5" + archive).hexdigest()[:20]
            variant["preview"] = f"data/pin/{digest}.bin"
        self.index.write_text(json.dumps(index))
        return index

    def test_incremental_downloads_verify_cache_and_refetch_unfingerprinted_files(self):
        self.assertEqual(catalog.INDEX, "data/library.json")
        (self.site / "data/catalog.json").write_text('{"items":[]}')
        self.publish_fingerprints()
        sync.sync(self.folder, **self.options)

        def downloads():
            self.index.write_bytes(self.index.read_bytes() + b" ")
            with patch.object(catalog, "read", wraps=catalog.read) as read:
                sync.sync(self.folder, **self.options)
                return [c.args[1] for c in read.call_args_list if c.args[0] == self.site
                        and c.args[1] != catalog.INDEX]

        other = ["data/pin/kit.sc", "data/pin/tool.sc"]
        self.assertCountEqual(downloads(), other)
        # Damage one cache file. A valid ZIP with the wrong design must also be rejected.
        short = (self.site / "data/pin/short.sc").read_bytes()
        cached = self.folder / "solidparts-cache-v1" / (catalog.fingerprint(short) + ".sc")
        cached.write_bytes((self.site / "data/pin/long.sc").read_bytes())
        self.assertCountEqual(downloads(), [*other, "data/pin/short.sc"])
        self.assertEqual(cached.read_bytes(), short)
        # A changed primary at the same URL must not be satisfied by old bytes.
        with zipfile.ZipFile(self.site / "data/pin/long.sc", "a") as archive:
            archive.comment = b"new revision"
        self.publish_fingerprints()
        self.assertCountEqual(downloads(), [*other, "data/pin/long.sc"])

    def test_wrong_deployment_preserves_active_snapshot(self):
        previous = sync.sync(self.folder, **self.options)
        self.publish_fingerprints()
        (self.site / "data/pin/short.sc").write_bytes((self.site / "data/pin/long.sc").read_bytes())
        with self.assertRaisesRegex(ValueError, "short.sc does not match"):
            sync.sync(self.folder, **self.options)
        self.assertEqual(list(self.store.iterdir()), [self.store / previous])
        self.assertEqual(self.refreshes, [previous])

    def test_cache_cannot_escape_approved_folder(self):
        self.publish_fingerprints()
        self.folder.mkdir()
        try:
            (self.folder / "solidparts-cache-v1").symlink_to(self.site, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Cannot create a directory symlink: {exc}")
        with self.assertRaisesRegex(ValueError, "approved folder"):
            sync.sync(self.folder, **self.options)
        self.assertEqual(list(self.site.iterdir()), [self.site / "data"])
        self.assertFalse(self.refreshes)

    def test_reject_changed_site_while_staging(self):
        write = sync.feed.write_snapshot

        def change_site(*args):
            write(*args)
            self.index.write_bytes(self.index.read_bytes() + b" ")

        with patch.object(sync.feed, "write_snapshot", side_effect=change_site):
            with self.assertRaisesRegex(ValueError, "changed"):
                sync.sync(self.folder, **self.options)
        self.assertEqual(list(self.store.iterdir()), [])
        self.assertFalse(self.refreshes)

    def test_broken_model_preserves_previous_revision(self):
        previous = sync.sync(self.folder, **self.options)
        self.index.write_bytes(self.index.read_bytes() + b" ")
        (self.site / "data/pin/tool.sc").write_bytes(b"broken")
        with redirect_stderr(StringIO()) as err:
            result = sync.main(["--folder", str(self.folder), "--site", str(self.site),
                                "--plugins-dir", str(self.plugins), "--cli", "test-cli"])
        self.assertEqual(result, 1)
        self.assertIn("data/pin/tool.sc", err.getvalue())
        self.assertEqual(list(self.store.iterdir()), [self.store / previous])
        self.assertEqual(self.refreshes, [previous])

    def test_check_grants_before_download(self):
        for changes in ({"status": "stale"}, {"package_hash": "b" * 64}, {"folders": []},
                        {"folders": [{"name": "catalog", "folder": str(self.site), "read": True}]},
                        {"folders": [{"name": "catalog", "folder": str(self.folder), "read": False}]}):
            with self.subTest(changes=changes), patch.dict(self.grant, changes):
                with patch.object(catalog, "read", side_effect=AssertionError("Unexpected read")):
                    with self.assertRaises(RuntimeError):
                        sync.sync(self.folder, **self.options)
        self.assertFalse(self.store.exists())

    def test_retry_activation_from_completed_snapshot(self):
        with patch.object(sync, "approved_plugin", return_value=lambda entry, **kw: {"revision": ""}):
            with self.assertRaisesRegex(ValueError, "did not activate"):
                sync.sync(self.folder, **self.options)
        with patch.object(sync, "download_models", side_effect=AssertionError("Repeated download")):
            digest = sync.sync(self.folder, **self.options)
        self.assertEqual(self.refreshes, [digest])

    def test_reject_symlink_outside_granted_folder(self):
        self.folder.mkdir()
        try:
            self.store.symlink_to(self.site, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Cannot create a directory symlink: {exc}")
        with self.assertRaisesRegex(ValueError, "approved folder"):
            sync.sync(self.folder, **self.options)
        self.assertEqual(list(self.site.iterdir()), [self.site / "data"])
        self.assertFalse(self.refreshes)

    def test_watch_retries_hourly(self):
        with patch.object(sync, "sync", side_effect=[OSError("Offline"), "abc"]) as update, \
                patch.object(sync.time, "sleep", side_effect=[None, KeyboardInterrupt]) as sleep, \
                redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out:
            self.assertEqual(sync.main(["--watch"]), 130)
        self.assertEqual(update.call_count, 2)
        self.assertEqual(sleep.call_args_list, [call(3600), call(3600)])
        self.assertIn("Offline", err.getvalue())
        self.assertIn("abc", out.getvalue())


if __name__ == "__main__":
    unittest.main()
