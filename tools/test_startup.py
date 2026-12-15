"""Exercise the optional macOS login job with a temporary home and no launchd access."""

import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        home = patch.dict(os.environ, HOME=str(self.home))
        home.start()
        self.addCleanup(home.stop)
        self.assertEqual(Path.home(), self.home)
        launch = patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
        self.run = launch.start()
        self.addCleanup(launch.stop)
        self.domain = f"gui/{os.getuid()}"
        self.client = self.home / "Library/Application Support/SolidParts/solidparts-sync.pyz"
        self.agent = self.home / "Library/LaunchAgents/io.solidparts.catalog.plist"
        self.folder = self.home / "Каталог & parts"
        self.folder.mkdir()
        self.archive = self.home / "solidparts-sync.pyz"
        self.package("first")

    def package(self, version):
        with zipfile.ZipFile(self.archive, "w") as app:
            for name in ("__main__", "catalog", "feed", "sync", "startup"):
                app.writestr(f"{name}.py", f"# {version}")

    def test_enable_disable_and_reinstall(self):
        settings = self.folder / "settings.json"
        settings.write_text("{}")
        startup.disable()
        self.run.assert_not_called()
        startup.enable(self.archive, self.folder)
        self.assertEqual(self.client.read_bytes(), self.archive.read_bytes())
        self.assertEqual(plistlib.loads(self.agent.read_bytes()), {
            "Label": "io.solidparts.catalog", "RunAtLoad": True, "StartInterval": 3600,
            "ProgramArguments": [os.path.abspath(sys.executable), str(self.client),
                                 "--folder", str(self.folder)]})
        for path in (self.agent, self.client):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run.call_args.args[0], [
            "/bin/launchctl", "bootstrap", self.domain, str(self.agent)])
        startup.disable()
        self.assertEqual(self.run.call_args.args[0], [
            "/bin/launchctl", "bootout", self.domain + "/io.solidparts.catalog"])
        self.assertFalse(self.agent.exists())
        self.assertEqual(self.client.read_bytes(), self.archive.read_bytes())
        self.assertEqual(settings.read_text(), "{}")
        self.package("second")
        startup.enable(self.archive, self.folder)
        self.assertEqual(self.client.read_bytes(), self.archive.read_bytes())

    def test_unrelated_files_left_alone(self):
        self.agent.parent.mkdir(parents=True)
        for data in (b"other", plistlib.dumps({"Label": "io.solidparts.catalog",
                                               "ProgramArguments": ["/usr/bin/other"]})):
            self.agent.write_bytes(data)
            with self.assertRaises(ValueError):
                startup.enable(self.archive, self.folder)
            with self.assertRaises(ValueError):
                startup.disable()
            self.assertEqual(self.agent.read_bytes(), data)
            self.assertFalse(self.client.exists())
        self.agent.unlink()
        self.client.parent.mkdir(parents=True)
        self.client.write_bytes(b"other")
        with self.assertRaises(ValueError):
            startup.enable(self.archive, self.folder)
        self.assertEqual(self.client.read_bytes(), b"other")
        self.run.assert_not_called()

    def test_reject_catalog_as_install_location_and_redirected_paths(self):
        with self.assertRaises(ValueError):
            startup.enable(self.archive, self.home)
        self.client.parent.parent.mkdir(parents=True)
        self.client.parent.symlink_to(self.folder)
        with self.assertRaises(ValueError):
            startup.enable(self.archive, self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.run.assert_not_called()

    def test_bootstrap_failure_rolls_back(self):
        failure = subprocess.CompletedProcess([], 5, stderr="unavailable")
        success = subprocess.CompletedProcess([], 0)
        self.run.side_effect = [failure, success, success, failure, success]
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            startup.enable(self.archive, self.folder)
        self.assertFalse(self.agent.exists())
        self.assertFalse(self.client.exists())
        startup.enable(self.archive, self.folder)
        previous = self.client.read_bytes(), self.agent.read_bytes()
        self.package("second")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            startup.enable(self.archive, self.folder / "new")
        self.assertEqual((self.client.read_bytes(), self.agent.read_bytes()), previous)
        self.assertEqual([call.args[0][1] for call in self.run.call_args_list],
                         ["bootstrap", "bootstrap", "bootout", "bootstrap", "bootstrap"])

    def test_bootout_failure_preserves_job_unless_already_unloaded(self):
        startup.enable(self.archive, self.folder)
        self.run.return_value = subprocess.CompletedProcess([], 1, stderr="denied")
        with self.assertRaisesRegex(RuntimeError, "denied"):
            startup.disable()
        self.assertTrue(self.agent.is_file())
        self.run.return_value = subprocess.CompletedProcess([], 113)
        startup.disable()
        self.assertFalse(self.agent.exists())


if __name__ == "__main__":
    unittest.main()
