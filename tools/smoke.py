"""Exercise the actual installer, geometry, undo, redo and save in an isolated profile."""

import argparse
import json
from math import isclose
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

URL = "https://github.com/defencore/solidparts-plugin"
MAC_CLI = "/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli"


def cli_path():
    return (os.environ.get("SOLIDCRAFT_CLI") or shutil.which("solidcraft-cli")
            or (MAC_CLI if Path(MAC_CLI).is_file() else "solidcraft"))


def run_cli(*args, **options):
    # cli_path() already used the override. The PyPI launcher would otherwise
    # exec itself when SOLIDCRAFT_CLI points to the launcher.
    env = os.environ.copy()
    env.pop("SOLIDCRAFT_CLI", None)
    return subprocess.run(args, env=env, check=True, timeout=180, **options)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify(source, cli):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        host = [cli, "--plugins-dir", str(root / "plugins"), "--keep-plugin-approvals"]

        def execute(*args, script=None):
            result = run_cli(*host, *args, input=script, text=True, stdout=subprocess.PIPE)
            return json.loads(result.stdout)

        def install(**options):
            return execute("exec", "plugin.install", json.dumps({**source, **options}))

        info = install(dry_run=True)
        grants = info["permissions"]
        check(info["id"] == "solidparts" and info["commands"] == ["component.insert_design", "view.fit"]
              and grants["command_groups"] == ["file"] and not any(
                  grants[key] for key in ("net", "clock", "files", "input_folder")
              ), "Unexpected plugin identity or permissions")
        package = install(approval=info["approval"], archive=info["archive"],
                          approve={"command_groups": ["file"]})
        check(package["installed"], "Plugin was not installed")
        print(f'Installed SolidParts {info["version"]} with SHA-256 {info["archive"]}')
        model = root / "test.sc"
        steps = [
            {"command": "plugin.run", "params": {
                "entry": "insert", "path": package["folder"], "approval": info["approval"],
                "params": {"part": "flat-washer", "size": "m6",
                           "position": True, "x": 20, "y": 5, "z": 3},
            }},
            {"command": "inspect.measure"},
            {"command": "edit.undo"},
            {"command": "inspect.measure"},
            {"command": "edit.redo"},
            {"command": "inspect.measure"},
        ]
        replies = execute("run", "-", "--results", "--save", str(model), script=json.dumps(steps))
        check(replies[3]["body_count"] == 0, "Undo did not remove the washer")
        # Reopen without access to the plugin or the original downloaded files.
        host[2] = str(root / "empty")
        for result in [replies[1], replies[5], execute("eval", str(model))]:
            check(result["body_count"] == 1, "Expected one solid after insertion, redo and reopen")
            body = result["bodies"][0]
            bounds = body["bbox"]["min"] + body["bbox"]["max"]
            expected = [14, -1, 3, 26, 11, 4.6]
            check(body["closed"] and all(isclose(a, b, abs_tol=1e-6)
                                         for a, b in zip(bounds, expected, strict=True)),
                  f"Unexpected washer dimensions or placement: {bounds}")
        print("Verified insertion, dimensions, undo, redo and reopening without the plugin.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", action="store_true", help="Check the latest GitHub release")
    args = parser.parse_args()
    verify({"url": URL} if args.url else {"path": "dist/solidparts.zip"}, cli_path())
