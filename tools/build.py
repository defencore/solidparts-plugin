"""Generate a native, illustrated SolidCraft dialog and package the tested component."""

import argparse
import json
from functools import lru_cache
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import zstandard
from PIL import Image

import covers
import feed
import search
import smoke
from feed import compact, choice, sizes

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PACKAGE = BUILD / "solidparts"
ARCHIVE = ROOT / "dist/solidparts.zip"
TARGET = "wasm32-unknown-unknown"


def field(title, kind="string", **options):
    return {"type": kind, "title": title, **options}


def classify_models(items):
    # Only replay designs that can be represented in the host component tree.
    data = (BUILD / "models.bin").read_bytes()

    @lru_cache(maxsize=4)
    def block(start, length):
        return zstandard.ZstdDecompressor().decompress(data[start:start + length])

    def load(location):
        start, length, pos, size = location
        return block(start, length)[pos:pos + size]

    for item in items:
        for variant in item["variants"]:
            feed.classify(variant, load)
    (BUILD / "groups.json").write_bytes(compact([[i["id"], i["group"]] for i in items]))
    (BUILD / "menu.json").write_bytes(compact(feed.menu(items)))


def make_index(items):
    # The dialog hook gets 10M instructions per interaction. Decode only one
    # family's menu and one size record, even for catalogs with thousands of sizes.
    index = {}
    records = bytearray()

    def store(value):
        start = len(records)
        records.extend(compact(value))
        return [start, len(records)]

    for item in items:
        choices = list(sizes(item))
        variants = {}
        for variant in item["variants"]:
            variants[variant["id"]] = store(feed.details(item, variant))
        index[item["id"]] = store({
            "description": item["description"],
            "choices": choices,
            "variants": variants,
        })
    (BUILD / "index.json").write_bytes(compact(index))
    (BUILD / "records.bin").write_bytes(records)


def picture(item):
    name = f'pictures/{item["id"]}.png'
    path = BUILD / "images" / (item["id"] + Path(item["image"]).suffix)
    with Image.open(path) as source:
        source.thumbnail((320, 320), Image.Resampling.LANCZOS)
        source.save(PACKAGE / name, "PNG")
    return name


def menu(catalog):
    parts = []
    for item in catalog["items"]:
        groups = item["group"].split("/")
        ancestors = ["/".join(groups[:n + 1]) for n in range(len(groups))]
        title = " · ".join(filter(None, (item["name"], item.get("standard"))))
        parts.append(choice(item["id"], title, **{
            "x-solidcraft-image": picture(item),
            "x-solidcraft-when": {"field": "category", "in": ["all", *ancestors]},
        }))
    categories = covers.choices(catalog, parts, PACKAGE)
    # Only shown if the optional data feed has families outside this release.
    # Keep a real family first when the host resets a changed category.
    parts.append(choice("__new", "New arrivals", **{
        "x-solidcraft-image": categories[0]["x-solidcraft-image"],
    }))
    properties = {
        "category": field("Category", default="all", oneOf=categories),
        "part": field("Part", oneOf=parts, default=parts[0]["const"]),
        "fresh": field("New part", **{"x-solidcraft-choices": "hook",
                       "x-solidcraft-visible-when": {"field": "part", "eq": "__new"}}),
        "size": field("Size", **{"x-solidcraft-choices": "hook"}),
        "mode": field("Insert", default="model", oneOf=[
            choice("model", "Part only"),
            choice("kit", "Part + tool"),
            choice("tool", "Tool only"),
        ]),
        "method": field("Geometry", default="auto", oneOf=[
            choice("auto", "Parametric"),
            choice("snapshot", "Fixed"),
        ]),
        "details": field("Show specs", "boolean", default=False),
        "position": field("Set placement", "boolean", default=False),
    }
    placement = {"x-solidcraft-visible-when": {"field": "position", "eq": True}}
    for axis in ("x", "y", "z"):
        properties[axis] = field(f"{axis.upper()} offset", "number", unit="mm",
                                 default=0, minimum=-1e7, maximum=1e7, **placement)
    properties["axis"] = field("Rotation axis", enum=["X", "Y", "Z"], default="Z", **placement)
    properties["angle"] = field("Rotation", "number", unit="deg", default=0,
                                minimum=-360, maximum=360, **placement)
    properties["fit"] = field("Fit view", "boolean", default=True)
    return {
        "type": "object", "additionalProperties": False,
        "x-solidcraft-icon": "solidparts.svg",
        "title": "SolidParts",
        "x-solidcraft-submit-label": "Insert",
        "x-solidcraft-field-order": "declared",
        # SolidCraft strips the file command group from all viewport previews.
        "x-solidcraft-preview": False,
        "properties": properties,
    }


def manifest(catalog, version):
    parts = len(catalog["items"])
    sizes_count = sum(len(i["variants"]) for i in catalog["items"])
    print(f"Packaging {parts} component families and {sizes_count} sizes.", flush=True)
    picker = menu(catalog)
    api_fields = {k: prop for k, prop in picker["properties"].items()
                  if k not in ("part", "size", "fresh", "category")}
    api_fields.update(part=field("Part"), size=field("Size"), category=field("Category"))

    def api(name, effect, description, fields):
        return {"name": name, "effect": effect, "host_ui": False, "input_schema": {
            "type": "object", "description": description,
            "properties": fields, "additionalProperties": False,
        }}
    return {
        "id": "solidparts", "name": "SolidParts", "version": version,
        "min_host_version": "0.63.0",
        "description": f"Browse {parts} illustrated families and {sizes_count} sizes offline. For optional sync, choose a dedicated SolidParts folder.",
        "updates": {"github": "defencore/solidparts-plugin"},
        "capabilities": ["commands@0.2", "dialog@0.1", "user-storage@0.1"],
        "runtime": {
            "module": "solidparts.wasm",
            "commands": smoke.COMMANDS,
            "permissions": {"command_groups": ["file"], "files": [
                {"name": "catalog", "read": True, "write": False},
            ]},
            "entries": [{
                "name": "pick", "effect": "edit", "dialog_hook": True,
                "slots": [{"kind": "ribbon", "name": "Model", "label": "SolidParts"}],
                "input_schema": picker,
            }, api("insert", "edit", "Insert a SolidParts model using part and size IDs.", api_fields),
                api("status", "read", "Read the active catalog revision.", {}),
                api("refresh", "edit", "Activate a checked SolidParts Sync revision from the approved folder.",
                    {"revision": field("Revision", maxLength=64)}),
                *search.entries()],
            "limits": {"fuel": 2000000000, "memory_mib": 64, "deadline_ms": 5000},
        },
    }


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def build_sync():
    # Ship the opt-in client as a Python zip application. The plugin installer
    # only considers the .zip asset. No updater runs during plugin install.
    target = ARCHIVE.with_name("solidparts-sync.pyz")
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as app:
        for module in ("sync.py", "feed.py", "catalog.py", "startup.py"):
            app.write(ROOT / "tools" / module, module)
        app.writestr("__main__.py", "import sync\nraise SystemExit(sync.main())\n")
    run(sys.executable, "-S", target, "--help")


def build(version, cli):
    catalog = json.loads((BUILD / "catalog.json").read_bytes())
    if PACKAGE.exists():
        shutil.rmtree(PACKAGE)
    (PACKAGE / "pictures").mkdir(parents=True)
    classify_models(catalog["items"])
    make_index(catalog["items"])
    search.build_index(catalog, BUILD)
    (PACKAGE / "plugin.json").write_bytes(compact(manifest(catalog, version)))
    shutil.copyfile(ROOT / "assets/solidparts.svg", PACKAGE / "solidparts.svg")
    shutil.copytree(ROOT / "tests", PACKAGE / "tests")
    run("cargo", "build", "--locked", "--release", "--target", TARGET, "-p", "solidparts")
    run("cargo", "run", "--locked", "-q", "-p", "solidparts-pack", "--",
        ROOT / "target" / TARGET / "release/solidparts.wasm", PACKAGE / "solidparts.wasm")
    smoke.run_cli(cli, "plugin", "check", PACKAGE, cwd=ROOT)
    smoke.run_cli(cli, "plugin", "test", PACKAGE, "--require-cases", cwd=ROOT)
    ARCHIVE.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(ARCHIVE, "w") as archive:
        for path in sorted(PACKAGE.rglob("*")):
            relative = path.relative_to(PACKAGE)
            if path.is_file() and relative.parts[0] != "tests":
                info = zipfile.ZipInfo(relative.as_posix())
                archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    smoke.run_cli(cli, "plugin", "check", ARCHIVE, cwd=ROOT)
    smoke.verify({"path": str(ARCHIVE)}, cli)
    build_sync()
    print(f"Verified {ARCHIVE} ({ARCHIVE.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="1.0.0")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--site", type=Path, help="Read a built SolidParts site locally")
    source.add_argument("--reuse", action="store_true", help="Reuse the last completed catalog build")
    args = parser.parse_args()
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", args.version):
        parser.error("Use a major.minor.patch version.")
    if not args.reuse:
        site_args = ["--site", args.site.resolve()] if args.site else []
        run(sys.executable, "tools/catalog.py", *site_args)
    build(args.version, smoke.cli_path())
