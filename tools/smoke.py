"""Exercise the actual installer, geometry, undo, redo and save in an isolated profile."""

import argparse
import json
from math import isclose
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

URL = "https://github.com/defencore/solidparts-plugin"
COMMANDS = [
    "appearance.assign", "browser.visibility", "component.activate.parent", "component.create",
    "component.insert_design", "component.list", "component.metadata", "component.metadata.set", "config.configure", "config.rule",
    "config.rules", "joint.create", "joint.gear", "joint.motion_link", "joint.rack_pinion",
    "joint.screw", "material.assign", "material.create", "material.list", "occurrence.copy",
    "occurrence.move", "parameters.add", "parameters.change", "parameters.complete", "parameters.list", "timeline.add", "view.fit",
]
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


def install(host, source, catalog_folder=None):
    def request(**options):
        args = json.dumps({**source, **options})
        return json.loads(run_cli(*host, "exec", "plugin.install", args,
                                  text=True, stdout=subprocess.PIPE).stdout)

    info = request(dry_run=True)
    grants = info["permissions"]
    check(info["id"] == "solidparts" and sorted(info["commands"]) == sorted(COMMANDS)
          and grants["files"] == [{"name": "catalog", "read": True, "write": False}]
          and grants["command_groups"] == ["file"] and not any(
              grants[key] for key in ("net", "clock", "input_folder")
          ), "Unexpected plugin identity or permissions")
    approve = {"command_groups": ["file"]}
    if catalog_folder is not None:
        approve["folders"] = [{**grants["files"][0], "path": str(catalog_folder)}]
    package = request(approval=info["approval"], archive=info["archive"], approve=approve)
    check(package["installed"], "Plugin was not installed")
    print(f'Installed SolidParts {info["version"]} with SHA-256 {info["archive"]}')
    return info, package


def verify(source, cli):
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, SOLIDCRAFT_SETTINGS_DIR=folder):
        root = Path(folder)
        host = [cli, "--plugins-dir", str(root / "plugins"), "--keep-plugin-approvals"]

        def execute(*args, script=None):
            result = run_cli(*host, *args, input=script, text=True, stdout=subprocess.PIPE)
            return json.loads(result.stdout)

        info, package = install(host, source)

        def insert(part, size, **options):
            return {"command": "plugin.run", "params": {
                "entry": "insert", "path": package["folder"], "approval": info["approval"],
                "params": {"part": part, "size": size, **options},
            }}

        model = root / "test.sc"
        steps = [
            insert("flat-washer", "m6", position=True, x=20, y=5, z=3),
            {"command": "inspect.measure"},
            {"command": "edit.undo"},
            {"command": "inspect.measure"},
            {"command": "edit.redo"},
            {"command": "inspect.measure"},
        ]
        replies = execute("run", "-", "--results", "--save", str(model), script=json.dumps(steps))
        check(replies[3]["body_count"] == 0, "Undo did not remove the washer")
        first = replies[0]["result"]
        height = first["parameters"]["Height"]
        check(first["editable"] and first["features"] and height, "Missing editable washer history")
        # Insert the same size in the same project. Edit that copy without changing the first.
        duplicate = insert("flat-washer", "m6")
        pair = root / "pair.sc"
        second = execute("run", "-", "--in", str(model), "--results", "--save", str(pair),
                         script=json.dumps([duplicate]))[0]["result"]
        second_height = second["parameters"]["Height"]
        check(height != second_height, "Duplicate washers share a parameter")
        gear = root / "gear.sc"
        inserted, original = execute("run", "-", "--results", "--save", str(gear),
                                     script=json.dumps([insert("spur-gear", "z20"),
                                                        {"command": "inspect.measure"}]))
        teeth = inserted["result"]["parameters"]["Teeth"]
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
        edited = execute("eval", str(pair), "--param", f"{second_height}=2 mm")
        check(edited["body_count"] == 2, "Missing duplicate washer")
        boxes = sorted((b["bbox"] for b in edited["bodies"]), key=lambda box: box["min"][0])
        for box, expected in zip(boxes, (2, 1.6), strict=True):
            actual = box["max"][2] - box["min"][2]
            check(isclose(actual, expected, abs_tol=1e-6), f"Incorrect washer height: {actual}")
        # Changing tooth count requires a different profile, driven by configuration rules.
        updated = execute("eval", str(gear), "--param", f"{teeth}=24")
        check(updated["body_count"] == 1 and updated["bodies"][0]["closed"] and
              updated["bodies"][0]["bbox"]["max"][0] > original["bodies"][0]["bbox"]["max"][0],
              "Changing Teeth did not rebuild the gear")
        print("Verified dimensions, undo, redo, independent edits and gear rules after reopening without the plugin.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", action="store_true", help="Check the latest GitHub release")
    args = parser.parse_args()
    verify({"url": URL} if args.url else {"path": "dist/solidparts.zip"}, cli_path())
