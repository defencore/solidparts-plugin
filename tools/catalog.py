"""Prepare SolidParts catalog metadata, original images and indexed native designs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import quote
import zipfile

HOST = "solidparts.io"
SITE_URL = f"https://{HOST}/"
# The website reserves data/catalog.json for the smaller 1.0.5 plugin.
# library.json has all designs, including robotics and CNC assemblies.
INDEX = "data/library.json"
MODELS = ("model", "kitModel", "seatModel")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MIB = 1024 * 1024
CHUNK = 2 * MIB
connections = threading.local()


class CatalogChanged(ValueError):
    """The site switched revisions while we were fetching its files."""


def check(ok, message):
    if not ok:
        raise ValueError(message)


def download(path, limit):
    """Reuse one TLS connection per worker. Never follow redirects to other hosts."""
    for attempt in range(4):
        if not hasattr(connections, "client"):
            connections.client = HTTPSConnection(HOST, timeout=30)
        client = connections.client
        try:
            client.request("GET", "/" + quote(path), headers={"Cache-Control": "no-cache"})
            with client.getresponse() as response:
                # Newly deployed assets may briefly be missing at a CDN edge.
                if response.status in (404, 429) or response.status >= 500:
                    raise OSError(f"HTTP {response.status}")
                check(response.status == 200, f"{path}: HTTP {response.status}")
                data = response.read(limit + 1)
                if response.length:
                    raise OSError("Incomplete response")
                check(0 < len(data) <= limit, f"{path}: invalid download size")
                return data
        except (OSError, HTTPException) as exc:
            client.close()
            if attempt == 3:
                raise OSError(f"Failed to fetch {path}: {exc}") from exc
            time.sleep(2 ** attempt)


def read(site, path, limit=8 * MIB):
    if site is None:
        return download(path, limit)
    file = (site / path).resolve()
    check(file.is_relative_to(site.resolve()), f"Path outside site: {path}")
    check(0 < file.stat().st_size <= limit, f"{path}: invalid file size")
    return file.read_bytes()


def unique(rows, label, pattern=SLUG):
    check(isinstance(rows, list) and rows, f"Missing {label}")
    ids = set()
    for row in rows:
        key = row["id"]
        check(pattern.fullmatch(key) and key not in ids, f"Invalid or duplicate {label}: {key}")
        ids.add(key)
    return ids


def asset(path, item, endings):
    check(path.startswith("data/" + item + "/") and path.endswith(endings)
          and all(re.fullmatch(r"[A-Za-z0-9_-][\w. -]*", part, re.ASCII)
                  for part in path.split("/")), f"Unsafe asset path: {path}")
    return path


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def engineering(item, families):
    """Keep the site's engineering data, without viewer meshes or animation frames."""
    result = {key: item[key] for key in ("application", "principle", "order", "quote") if key in item}
    if item.get("machine"):
        result["machine"] = {k: item["machine"][k] for k in ("area", "drive", "application")}
    if item.get("operation"):
        cycle = item["operation"]
        phases = cycle["phases"]
        axes = []
        identifiers = {a["key"] for a in cycle["axes"]}
        check(isinstance(phases, list) and phases and all(isinstance(p, str) for p in phases)
              and len(identifiers) == len(cycle["axes"]), f'{item["id"]}: invalid operation')
        for axis in cycle["axes"]:
            # The first value is the initial pose, then one endpoint per phase.
            check(axis["kind"] in ("slider", "revolute") and isinstance(axis["values"], list)
                  and len(axis["values"]) == len(phases) + 1 and all(map(number, axis["values"]))
                  and ("driver" not in axis or axis["driver"] in identifiers and number(axis["ratio"])),
                  f'{item["id"]}: invalid axis {axis["key"]}')
            entry = {k: axis[k] for k in ("name", "key", "kind", "values", "driver", "ratio") if k in axis}
            entry["unit"] = "mm" if axis["kind"] == "slider" else "deg"
            axes.append(entry)
        result["operation"] = {"phases": phases, "axes": axes}
    if item.get("bom"):
        # Keep each direct line and its order reference. The same component may
        # be purchased in different cuts, or used inside a separate subassembly.
        rows = []
        for row in item["bom"]:
            part = row["item"]
            quantity = row["quantity"]
            check(part in families and type(quantity) is int and quantity > 0,
                  f'{item["id"]}: invalid component or quantity for {part}')
            stock = families[part]
            supply = ("build" if stock.get("bom") else "quote" if stock.get("quote") else
                      "make" if stock["source"] == "Custom" else "buy")
            entry = {"part": part, "name": stock["name"], "quantity": quantity, "supply": supply}
            order = row.get("order") or stock.get("order")
            if row.get("variant") is not None:
                variant = next((v for v in stock["variants"] if v["id"] == row["variant"]), None)
                check(variant is not None, f'{item["id"]}: unknown size for {part}')
                entry["size"] = row["variant"]
                # Mirror the website's purchase list only for a known size.
                if supply == "buy" and not order:
                    options = variant["options"]
                    if options.get("Thread"):
                        designation = " × ".join(filter(None, (options["Thread"], options.get("Length"))))
                    else:
                        designation = " · ".join(f"{k} {v}" for k, v in options.items())
                    order = " ".join(filter(None, (stock.get("standard"), designation)))
            if order:
                entry["order"] = order
            entry.update({k: row[k] for k in ("code", "note") if k in row})
            rows.append(entry)
        result["bom"] = rows
    return result


def select(data):
    groups = data["groups"]
    categories = unique(groups, "group", re.compile(SLUG.pattern + "(/" + SLUG.pattern + ")*"))
    for group in groups:
        check(group["parent"] == group["id"].rpartition("/")[0] and
              group["parent"] in categories | {""} and group["name"], "Invalid category")
    unique(data["items"], "item")
    families = {item["id"]: item for item in data["items"]}
    items = []
    for source in data["items"]:
        key = source["id"]
        item = {name: source[name] for name in (
            "id", "name", "description", "source", "standard", "keywords", "group", "image")}
        check(item["group"] in categories | {""} and item["name"], f"Invalid item: {key}")
        asset(item["image"], key, (".png", ".webp", ".jpg"))
        if info := engineering(source, families):
            item["engineering"] = info
        unique(source["variants"], f"{key} size")
        item["variants"] = []
        for variant in source["variants"]:
            config = {"id": variant["id"]}
            for field in ("options", "specs", "seat"):
                values = variant[field]
                check(isinstance(values, dict) and all(isinstance(v, str) for v in values.values()),
                      f"{key}: invalid {field}")
                config[field] = values
            for field in MODELS:
                if field == "model" or field in variant:
                    config[field] = asset(variant[field], key, ".sc")
            if variant.get("shafts"):
                config["shafts"] = []
                for shaft in variant["shafts"]:
                    check(number(shaft["nominal"]) and shaft["nominal"] > 0
                          and all(number(d) and d > 0 for d in shaft["diameters"]),
                          f"{key}: invalid shaft dimension")
                    config["shafts"].append({k: shaft[k] for k in ("port", "bore", "nominal", "diameters")})
            item["variants"].append(config)
        items.append(item)
    return {"groups": groups, "items": items}


def model_fingerprints(published, *, required=True):
    """Primary archives only. Kits and seat tools have no preview of their own."""
    result = {}
    for item in published["items"]:
        for variant in item["variants"]:
            if "preview" not in variant and not required:
                continue
            path = variant["model"]
            digest = Path(variant.get("preview", "")).stem
            check(re.fullmatch("[0-9a-f]{20}", digest) and result.setdefault(path, digest) == digest,
                  f"{path}: missing, invalid or inconsistent SolidParts preview fingerprint")
    return result


def fingerprint(raw):
    # SolidParts tools/meshes.mjs uses the versioned SHA-256 prefix of the archive.
    return hashlib.sha256(b"obj-v5" + raw).hexdigest()[:20]


def document(raw):
    # The insert_design command accepts standalone document JSON. Extra archive
    # entries could be resources needed by the model and cannot be discarded.
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        check(sorted(archive.namelist()) == ["container.json", "document.json"],
              "Expected a standalone SolidCraft design")
        check(archive.getinfo("container.json").file_size <= 65536 and
              archive.getinfo("document.json").file_size <= 4 * MIB, "Oversized document")
        check(json.loads(archive.read("container.json"))["format"] == "solidcraft-container/1",
              "Unsupported SolidCraft container")
        raw_doc = archive.read("document.json")
        data = json.loads(raw_doc.decode("utf-8"))
        check(re.fullmatch(r"solidcraft/[0-9]+", data["format"]) and
              isinstance(data["features"], list) and data["features"], "Invalid SolidCraft model")
        return raw_doc


def pack(catalog, assets, output):
    import zstandard

    compressor = zstandard.ZstdCompressor(level=10)
    locations = {}
    block = bytearray()
    pending = {}

    def flush():
        if block:
            frame = compressor.compress(block)
            start = output.tell()
            output.write(frame)
            for path, (offset, size) in pending.items():
                locations[path] = [start, len(frame), offset, size]
            block.clear()
            pending.clear()

    for item in catalog["items"]:
        for field in MODELS:
            for size in item["variants"]:
                path = size.get(field)
                if path and path not in locations and path not in pending:
                    try:
                        raw = document(assets[path])
                    except (ValueError, KeyError, zipfile.BadZipFile) as exc:
                        raise ValueError(f"{path}: {exc}") from exc
                    if len(block) + len(raw) > CHUNK:
                        flush()
                    pending[path] = (len(block), len(raw))
                    block.extend(raw)
            flush()
            for size in item["variants"]:
                if field in size:
                    size[field] = locations[size[field]]


def build(site, out, index_only=False, cache=None, source_catalog=None):
    source = read(site, INDEX, 16 * MIB)
    digest = hashlib.sha256(source).hexdigest()
    published = json.loads(source)
    catalog = select(published)
    out.mkdir(parents=True, exist_ok=True)
    if not index_only:
        # The site flattens catalog/<group>/<part>/ into data/<part>/.
        # Only use paths and identifiers validated by select().
        paths = {}
        models = set()
        for item in catalog["items"]:
            paths[item["image"]] = item["group"]
            for size in item["variants"]:
                models.add(size["model"])
                paths.update({size[k]: item["group"] for k in MODELS if k in size})

        def fetch(path):
            if source_catalog is not None:
                try:
                    return read(source_catalog, Path(paths[path]) / path.removeprefix("data/"))
                except FileNotFoundError:
                    # The site builds linked CNC and robotics models during deployment.
                    # Only fetch missing primary models, whose preview fingerprints
                    # we verify below. Keep the checkout authoritative for other files.
                    if path not in models:
                        raise
                    return read(site, path)
            target = cache / digest / path if cache else None
            if target and target.is_file():
                return read(cache / digest, path)
            data = read(site, path)
            if target:
                # An interrupted build must not leave a truncated cache entry.
                check(target.resolve().is_relative_to(cache.resolve()), "Invalid cache path")
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=target.parent) as folder:
                    staging = Path(folder) / "download"
                    staging.write_bytes(data)
                    staging.replace(target)
            return data

        print(f"Preparing {len(paths)} unique catalog assets.", flush=True)
        with ThreadPoolExecutor(max_workers=8) as pool:
            assets = {}
            total = 0
            for path, raw in zip(paths, pool.map(fetch, paths)):
                total += len(raw)
                check(total <= 256 * MIB, "Catalog assets exceed the build size limit")
                assets[path] = raw
        if source_catalog is not None:
            for path, expected in model_fingerprints(published).items():
                check(fingerprint(assets[path]) == expected,
                      f"{path} does not match the published SolidParts preview")
        if read(site, INDEX, 16 * MIB) != source:
            raise CatalogChanged("The catalog changed during the build. Retry.")
        images = out / "images"
        images.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as staging:
            models = Path(staging) / "models.bin"
            with models.open("wb") as output:
                pack(catalog, assets, output)
            for item in catalog["items"]:
                name = item["id"] + Path(item["image"]).suffix
                (images / name).write_bytes(assets[item["image"]])
            models.replace(out / "models.bin")
        (out / "catalog.json").write_text(
            json.dumps(catalog, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "catalog.sha256").write_text(digest + "\n", encoding="ascii")
    print(digest)


def build_remote(out, cache=None):
    # Pages can publish a new catalog while the release job is downloading.
    # Restart from the index so the package never mixes two revisions.
    for attempt in range(3):
        try:
            return build(None, out, cache=cache)
        except (CatalogChanged, OSError) as exc:
            if attempt == 2:
                raise
            print(f"{exc} Retrying the catalog download.", flush=True)
            time.sleep(10 * (attempt + 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, help="Read from a local copy of the built website")
    parser.add_argument("--source-catalog", type=Path, help="Read assets from the deployed SolidParts catalog tree")
    parser.add_argument("--out", type=Path, default=Path("build"))
    parser.add_argument("--cache", type=Path, help="Reuse asset downloads by catalog digest")
    parser.add_argument("--index-only", action="store_true", help="Only write the source digest")
    args = parser.parse_args()
    try:
        if args.site is None and not args.index_only and args.source_catalog is None:
            build_remote(args.out, args.cache)
        else:
            build(args.site, args.out, args.index_only, args.cache, args.source_catalog)
    except Exception as exc:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            message = str(exc).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error title=Catalog download::{message}", flush=True)
        raise
