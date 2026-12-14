"""Generate a native, illustrated SolidCraft dialog and package the tested component."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

from PIL import Image

import smoke
from catalog import SITE_URL

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PACKAGE = BUILD / "solidparts"
ARCHIVE = ROOT / "dist/solidparts.zip"
TARGET = "wasm32-unknown-unknown"


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def choice(key, title, **extra):
    return {"const": key, "title": title, **extra}


def field(title, kind="string", **options):
    return {"type": kind, "title": title, **options}


def sizes(item):
    """Keep option order, including labels when values alone would be ambiguous."""
    for variant in item["variants"]:
        options = variant["options"]
        if list(options) in (["Thread", "Length"], ["Diameter", "Length"]):
            label = " × ".join(options.values())
        else:
            label = " · ".join(f"{k} {v}" for k, v in options.items()) or variant["id"]
        yield choice(variant["id"], label)


def summary(values):
    return " · ".join(f"{k} {v}" for k, v in values.items())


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
        for variant, option in zip(item["variants"], choices):
            variants[variant["id"]] = store({
                "name": f'{item["name"]} · {option["title"]}',
                "specs": summary(variant.get("specs", {})),
                "fit": summary(variant.get("seat", {})),
                "model": variant["model"],
                "kit": variant.get("kitModel"),
                "tool": variant.get("seatModel"),
            })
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
    categories = [choice("all", "All categories")]
    for group in catalog["groups"]:
        label = group["name"]
        categories.append(choice(group["id"], ("    " if group["parent"] else "") + label))
    parts = []
    for item in catalog["items"]:
        groups = item["group"].split("/")
        ancestors = ["/".join(groups[:n + 1]) for n in range(len(groups))]
        title = " · ".join(filter(None, (item["name"], item.get("standard"))))
        parts.append(choice(item["id"], title, **{
            "x-solidcraft-image": picture(item),
            "x-solidcraft-when": {"field": "category", "in": ["all", *ancestors]},
        }))
    # Native availability rules reset a stale tool selection on family changes.
    def tool_choice(mode, key, label):
        ids = [i["id"] for i in catalog["items"] if any(v.get(key) for v in i["variants"])]
        return choice(mode, label, **{"x-solidcraft-when": {"field": "part", "in": ids}})

    properties = {
        "category": field("Category", default="all", oneOf=categories),
        "part": field("Component", oneOf=parts, default=parts[0]["const"],
                      description="Search the picture grid by name or standard.",
                      **{"x-solidcraft-help": SITE_URL}),
        "size": field("Size", **{"x-solidcraft-choices": "hook"}),
        "mode": field("Insert", default="model", oneOf=[
            choice("model", "Component only"),
            tool_choice("kit", "kitModel", "Component with mounting tool"),
            tool_choice("tool", "seatModel", "Mounting tool only"),
        ]),
        "details": field("Show specifications", "boolean", default=False),
        "position": field("Set placement", "boolean", default=False,
                          description="Position relative to the active component’s origin."),
    }
    placement = {"x-solidcraft-visible-when": {"field": "position", "eq": True}}
    for axis in ("x", "y", "z"):
        properties[axis] = field(f"{axis.upper()} offset", "number", unit="mm",
                                 default=0, minimum=-1e7, maximum=1e7, **placement)
    properties["axis"] = field("Rotation axis", enum=["X", "Y", "Z"], default="Z", **placement)
    properties["angle"] = field("Rotation", "number", unit="deg", default=0,
                                minimum=-360, maximum=360, **placement)
    properties["fit"] = field("Fit view after insert", "boolean", default=True)
    return {
        "type": "object", "additionalProperties": False,
        "x-solidcraft-icon": "solidparts.svg",
        "x-solidcraft-submit-label": "Insert component",
        "x-solidcraft-field-order": "declared",
        # SolidCraft strips the file command group from all viewport previews.
        "x-solidcraft-preview": False,
        "properties": properties,
    }


def manifest(catalog, version):
    parts = len(catalog["items"])
    sizes_count = sum(len(i["variants"]) for i in catalog["items"])
    print(f"Packaging {parts} component families and {sizes_count} sizes.", flush=True)
    return {
        "id": "solidparts", "name": "SolidParts", "version": version,
        "min_host_version": "0.63.0",
        "description": f"Browse {parts} component families and {sizes_count} sizes. Insert native parts and assemblies into your design, even offline.",
        "updates": {"github": "defencore/solidparts-plugin"},
        "capabilities": ["commands@0.2", "dialog@0.1"],
        "runtime": {
            "module": "solidparts.wasm",
            "commands": ["component.insert_design", "view.fit"],
            "permissions": {"command_groups": ["file"]},
            "entries": [{
                "name": "insert", "effect": "edit", "dialog_hook": True,
                "slots": [{"kind": "ribbon", "name": "Model", "label": "SolidParts"}],
                "input_schema": menu(catalog),
            }],
            "limits": {"fuel": 2000000000, "memory_mib": 64, "deadline_ms": 5000},
        },
    }


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def build(version, cli):
    catalog = json.loads((BUILD / "catalog.json").read_bytes())
    if PACKAGE.exists():
        shutil.rmtree(PACKAGE)
    (PACKAGE / "pictures").mkdir(parents=True)
    make_index(catalog["items"])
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
