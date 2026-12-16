"""Verify live catalog updates and editable insertions in an isolated, offline SolidCraft profile."""

import hashlib
import json
from math import isclose
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

import zstandard

import catalog
import smoke
from smoke import check

ROOT = Path(__file__).resolve().parents[1]


def write_site(site, *, extra=False, broken=False):
    """Make a tiny website from the bundled M6 model, without needing the original downloads."""
    build = ROOT / "build"
    data = json.loads((build / "catalog.json").read_bytes())
    washer = next(row for row in data["items"] if row["id"] == "flat-washer")
    m6 = next(row for row in washer["variants"] if row["id"] == "m6")
    start, length, offset, size = m6["model"]
    with (build / "models.bin").open("rb") as models:
        models.seek(start)
        block = zstandard.ZstdDecompressor().decompress(models.read(length))
    document = json.loads(block[offset:offset + size])
    height = next(p for p in document["params"] if p["name"] == "Height")

    def family(part, name, sizes):
        image = washer["image"].replace("flat-washer", part)
        (site / image).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(build / "images" / ("flat-washer" + Path(image).suffix), site / image)
        variants = []
        for key, thickness in sizes:
            model = f"data/{part}/{key}.sc"
            height["expr"] = thickness
            with zipfile.ZipFile(site / model, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("container.json", '{"format":"solidcraft-container/1"}')
                model_data = dict(document, features=[]) if key == "broken" else document
                archive.writestr("document.json", json.dumps(model_data))
            fingerprint = catalog.fingerprint((site / model).read_bytes())
            variants.append(dict(m6, id=key, model=model, preview=f"data/{part}/{fingerprint}.bin",
                                 options={"Screw size": key.upper()},
                                 specs={**m6["specs"], "Thickness": thickness},
                                 seat={**m6["seat"], "Screw size": key.upper(), "Stack height": thickness}))
        return dict(washer, id=part, name=name, image=image, variants=variants)

    sizes = [("m6", "1.6 mm")]
    if extra:
        sizes.append(("m6-thick", "2.5 mm"))
    if broken:
        sizes.append(("broken", "1 mm"))
    items = [family("flat-washer", washer["name"], sizes),
             family("sync-washer", "Sync washer", [("s6", "1.6 mm")])]
    if not extra:
        # Exercise several settings pages, then remove these families while
        # keeping a design that references a part from the last page.
        items.extend(family(f"test-washer-{n:02}", f"Test washer {n}", [("s6", "1.6 mm")])
                     for n in range(12))
    groups = [g for g in data["groups"] if (washer["group"] + "/").startswith(g["id"] + "/")]
    index = json.dumps({"groups": groups, "items": items}).encode()
    (site / catalog.INDEX).write_bytes(index)
    return hashlib.sha256(index).hexdigest()


def check_height(result, expected):
    check(result["body_count"] == 1 and result["bodies"][0]["closed"], "Expected one closed washer")
    box = result["bodies"][0]["bbox"]
    actual = box["max"][2] - box["min"][2]
    check(isclose(actual, expected, abs_tol=1e-6), f"Washer height {actual}, expected {expected}")


def verify():
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, SOLIDCRAFT_SETTINGS_DIR=tmp):
        root = Path(tmp)
        site, folder, plugins = root / "site", root / "catalog", root / "plugins"
        folder.mkdir()
        first = write_site(site)
        cli = smoke.cli_path()
        host = [cli, "--plugins-dir", str(plugins), "--keep-plugin-approvals"]
        info, package = smoke.install(host, {"path": str(ROOT / "dist/solidparts.zip")}, catalog_folder=folder)

        def execute(*args, steps=None):
            script = json.dumps(steps) if steps else None
            result = smoke.run_cli(*host, *args, text=True, input=script, stdout=subprocess.PIPE)
            return json.loads(result.stdout)

        def plugin(entry, **params):
            return {"command": "plugin.run", "params": {
                "entry": entry, "path": package["folder"], "approval": info["approval"], "params": params,
            }}

        def call(entry, **params):
            return execute("run", "-", "--results", steps=[plugin(entry, **params)])[0]["result"]

        def sync(expected, *, fails=False):
            args = [sys.executable, "-B", "-S", str(ROOT / "dist/solidparts-sync.pyz"), "--site", str(site),
                    "--folder", str(folder), "--plugins-dir", str(plugins), "--cli", cli]
            result = subprocess.run(args, text=True, capture_output=True, timeout=180)
            if fails:
                check(result.returncode != 0 and "broken.sc" in result.stderr,
                      f"Expected rejection of the malformed model: {result.stdout} {result.stderr}")
            else:
                check(result.returncode == 0, f"Catalog sync failed: {result.stdout} {result.stderr}")
            check(call("status")["revision"] == expected, "Wrong catalog revision after sync")
            check(execute("exec", "plugin.grants") == grants, "Catalog sync changed plugin approvals")

        def insert(entry, part, size, thickness, **options):
            path = root / f"{entry}-{part}-{size}.sc"
            steps = [plugin(entry, part=part, size=size, **options), {"command": "inspect.measure"}]
            reply, measured = execute("run", "-", "--results", "--save", str(path), steps=steps)
            item = reply["result"]
            check(item["part"] == options.get("fresh", part) and item["size"] == size,
                  f"{entry} selected the wrong washer")
            check(item["editable"] and item["features"], f"{entry} lost editable history")
            check_height(measured, thickness)
            return path, item

        grants = execute("exec", "plugin.grants")
        check(any(g["id"] == "solidparts" and g["status"] == "current" and g["package_hash"] == info["approval"]
                  for g in grants["grants"]), "Missing approval for the reviewed plugin")
        sync(first)
        check(any(i["id"] == "sync-washer" for i in call("search", query="sync washer")["items"]),
              "New family missing in search")
        check(any(i["id"] == "s6" and "model" in i["editable_modes"]
                  for i in call("sizes", part="sync-washer")["items"]), "New editable size missing")
        hits = call("match", filters={"Thickness": "1.6 mm"}, part="sync-washer")
        check(hits["total"] == 1 and hits["items"][0]["size"] == "s6", "Missing synced dimension index")
        check(call("engineering", part="sync-washer")["part"] == "sync-washer", "Missing new family data")
        design = call("describe", part="sync-washer", size="s6")
        check(any(p["name"] == "Height" and p["editable"] and p["value"] == 1.6
                  for p in design["parameters"]), "Missing synced parameter defaults")
        insert("insert", "sync-washer", "s6", 2, require_editable=True, changes={"Height": "2 mm"})
        saved, item = insert("pick", "__new", "s6", 1.6, fresh="test-washer-11")
        check(not call("sizes", part="flat-washer", query="m6-thick")["items"], "Unexpected size before sync")
        second = write_site(site, extra=True)
        sync(second)
        hits = call("match", filters={"Thickness": {"min": 2, "unit": "mm"}})
        check(hits["total"] == 1 and hits["items"][0]["size"] == "m6-thick", "Stale dimension index")
        check(not call("search", query="test-washer-11")["items"], "Stale synced family")
        # An agent must be able to edit a previously saved GUI insertion even
        # when its source family is absent from the new catalog.
        changed, measured = execute("run", "-", "--in", str(saved), "--results", steps=[
            plugin("configure", component=item["component"], changes={"Height": "3 mm"}),
            {"command": "inspect.measure"},
        ])
        check(changed["result"]["part"] == "test-washer-11", "Lost component identity after sync")
        check_height(measured, 3)
        check(any(i["id"] == "m6-thick" for i in call("sizes", part="flat-washer")["items"]),
              "New size missing from the existing family")
        insert("pick", "flat-washer", "m6", 1.6)
        write_site(site, extra=True, broken=True)
        sync(second, fails=True)
        insert("insert", "flat-washer", "m6-thick", 2.5)
        # The saved design must rebuild from its own history even without the catalog or plugin.
        host[2] = str(root / "empty")
        height = item["parameters"]["Height"]
        check_height(execute("eval", str(saved), "--param", f"{height}=2 mm"), 2)
        print("Verified new families and sizes, native selection, editable geometry and failed update recovery.")


if __name__ == "__main__":
    verify()
