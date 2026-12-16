"""Generate a native, illustrated SolidCraft dialog and package the tested component."""

import argparse
from collections import Counter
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
    (BUILD / "menu.zst").write_bytes(zstandard.ZstdCompressor(level=12).compress(compact(feed.menu(items))))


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
            # Initializing the Wasm data segments counts against the dialog's
            # fuel budget. Store the family name and category once. The size
            # title is already in choices and its URL follows from the IDs.
            details = feed.details(item, variant)
            for key in ("category", "name", "source_url"):
                del details[key]
            if not details["assembly_modes"]:
                del details["assembly_modes"]
            variants[variant["id"]] = store({k: v for k, v in details.items() if v is not None})
        index[item["id"]] = store({
            "name": item["name"],
            "category": item["group"],
            "choices": choices,
            "variants": variants,
        })
    # Static slices let the hook narrow just the visible page and binary-search
    # one part without parsing the entire catalog on each keystroke. Only
    # quoted, validated ASCII slugs and integer offsets go into the tables.
    rows = [f"({json.dumps(key)}, {start}..{end})" for key, (start, end) in sorted(index.items())]
    (BUILD / "index.rs").write_text("&[\n" + ",\n".join(rows) + "\n]\n")
    pages = []
    for key, page in part_pages(items).items():
        groups = [f'({json.dumps(i["id"])}, {json.dumps(i["group"])})' for i in page]
        pages.append(f'({json.dumps(key)}, &[\n' + ",\n".join(groups) + "\n])")
    (BUILD / "groups.rs").write_text("&[\n" + ",\n".join(pages) + "\n]\n")
    (BUILD / "records.bin").write_bytes(records)


def pictures(catalog):
    paths = {}
    originals = {i["id"]: BUILD / "images" / (i["id"] + Path(i["image"]).suffix)
                 for i in catalog["items"]}
    # Paths repeat in every part and category choice. Keep them short so
    # the full illustrated dialog and agent schemas fit in 128 KiB.
    for key, group in enumerate(covers.picture_groups(catalog)):
        images = [originals[item["id"]] for item in group]
        name = f"{key:x}.png"
        if len(group) == 1:
            with Image.open(images[0]) as source:
                source.thumbnail((320, 320), Image.Resampling.LANCZOS)
                source.save(PACKAGE / name, "PNG")
        else:
            covers.montage(PACKAGE, f"{key:x}", images)
        for item in group:
            paths[item["id"]] = name
    return paths, originals


def part_pages(items):
    # SolidCraft validates only the first 256 oneOf constants. Leave one slot
    # on every page for synced families and keep whole branches together.
    limit = 255
    branches = {}
    for item in items:
        branches.setdefault(item["group"].split("/")[0], []).append(item)
    pages = [[]]
    for branch in branches.values():
        # A large branch such as CNC includes several product lines. Only split
        # a leaf across pages when that leaf itself exceeds SolidCraft's limit.
        if len(pages[-1]) + len(branch) > limit and pages[-1]:
            pages.append([])
        first = len(pages) - 1
        leaves = {}
        for item in branch:
            leaves.setdefault(item["group"], []).append(item)
        for leaf in leaves.values():
            for start in range(0, len(leaf), limit):
                chunk = leaf[start:start + limit]
                page = next((p for p in pages[first:] if len(p) + len(chunk) <= limit), None)
                if page is None:
                    pages.append(chunk)
                else:
                    page.extend(chunk)
    order = {item["id"]: index for index, item in enumerate(items)}
    return {("part" if n == 1 else f"part_{n}"): sorted(page, key=lambda i: order[i["id"]])
            for n, page in enumerate(pages, 1)}


def picker_fields(catalog):
    parts = []
    images, originals = pictures(catalog)
    names = Counter(item["name"] for item in catalog["items"])
    for item in catalog["items"]:
        title = item["name"]
        standard = item.get("standard") or ""
        if names[title] > 1 or standard.startswith(("ISO ", "DIN ", "EN ")):
            title += " · " + (standard or item["id"])
        parts.append(choice(item["id"], title, **{covers.IMAGE: images[item["id"]]}))
    categories = covers.choices(catalog, parts, PACKAGE, originals)
    fields = {"category": field("Category", default="all", oneOf=categories)}
    options = {part["const"]: part for part in parts}
    pages = part_pages(catalog["items"])
    # The dialog hook filters the visible page from groups.rs. Repeating
    # ancestry in every row alone would cost over 95 KiB. The page selector
    # itself only appears when a category actually spans multiple pages.
    sections = {}
    for key, page in pages.items():
        paths = {"all"}
        for item in page:
            path = item["group"]
            while path:
                paths.add(path)
                path = path.rpartition("/")[0]
        sections[key] = sorted(paths)
    shared = [c["const"] for c in categories if sum(c["const"] in s for s in sections.values()) > 1]
    if shared:
        choices = [choice(key, f"{n} · {len(page)} parts", **{
            "x-solidcraft-when": {"field": "category", "in": [g for g in sections[key] if g in shared]},
        }) for n, (key, page) in enumerate(pages.items(), 1)]
        fields["page"] = field("Page", default="part", oneOf=choices, **{
            "x-solidcraft-visible-when": {"field": "category", "in": shared},
        })
    for key, page in pages.items():
        rows = [options[item["id"]] for item in page]
        rows.append(choice("__new", "New arrivals", **{covers.IMAGE: categories[0][covers.IMAGE]}))
        fields[key] = field("Part", oneOf=rows, default=rows[0]["const"])
        if shared:
            conditions = [{"field": "page", "eq": key}]
            direct = [c for c in sections[key] if c not in shared]
            if direct:
                conditions.append({"field": "category", "in": direct})
            fields[key]["x-solidcraft-visible-when"] = {"any": conditions}
    fields["fresh"] = field("New part", **{"x-solidcraft-choices": "hook",
        "x-solidcraft-visible-when": {"any": [{"field": key, "eq": "__new"} for key in pages]}})
    return fields


def menu(catalog):
    properties = {
        **picker_fields(catalog),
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
                  if k not in ("part", "size", "fresh", "category", "page") and not k.startswith("part_")}
    api_fields.pop("details", None)
    model = {"part": field("Family ID from solidparts.search"),
             "size": field("Size ID from solidparts.sizes (defaults to first)"),
             "mode": api_fields["mode"]}
    component = {"component": field("Component ID from solidparts.insert or instances", "integer", minimum=1)}
    changes = field("Dimension overrides", "object", minProperties=1,
                    description="Local editable names from describe or parameters, e.g. {\"Ratio\":3.5,\"FaceWidth\":\"8 mm\"}. Use numbers in the listed units or numeric strings with units.",
                    additionalProperties={"oneOf": [{"type": "number"}, {"type": "string"}]})
    api_fields.update(**model, category=field("Category"), changes=changes,
                      require_editable=field("Reject fixed geometry", "boolean", default=False))

    def api(name, effect, description, fields, required=()):
        return {"name": name, "effect": effect, "host_ui": False, "input_schema": {
            "type": "object", "description": description,
            "properties": fields, "additionalProperties": False, "required": list(required),
        }}
    return {
        "id": "solidparts", "name": "SolidParts", "version": version,
        "min_host_version": "0.63.0",
        "description": (f"{parts} families and {sizes_count} sizes offline. "
                        "Match dimensions, read bills of materials and preview motion through MCP. "
                        "Insert parts, edit parameters and drive mechanisms. "
                        "Optional sync reads a SolidParts folder."),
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
            }, api("describe", "read", "Inspect a size before inserting. Returns parameter defaults, units, allowed values, editability and joint controls.", model, ["part"]),
                api("insert", "edit", "Insert a part or mechanism, optionally with changes from describe. Keep the component ID for configure and input joint IDs for joint.drive.", api_fields, ["part"]),
                api("instances", "read", "Find SolidParts components in the current design, including saved designs. Use their component IDs with parameters.", {
                    "offset": field("Component offset", "integer", minimum=0, default=0),
                    "limit": field("Components to scan", "integer", minimum=1, maximum=100, default=100),
                }),
                api("parameters", "read", "Read values, units, names, editable inputs and joint IDs of one component. Drive only joints with control=input.", component, ["component"]),
                api("configure", "edit", "Change one inserted component in a single undo step. Read parameters first. Returns rebuilt values including derived dimensions.", {**component, "changes": changes}, ["component", "changes"]),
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
    PACKAGE.mkdir(parents=True)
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
            # Exclude Finder metadata and test fixtures from the 256-file allowance.
            if path.is_file() and (relative.as_posix() in {"plugin.json", "solidparts.wasm", "solidparts.svg"}
                                   or (path.suffix == ".png" and relative.parts[0] != "tests")):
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
