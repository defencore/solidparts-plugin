"""Catalog format shared by the packaged plugin and the standalone sync client."""

import hashlib
import json
import re

from catalog import MIB, SITE_URL, check, document

MODES = (("model", "model"), ("kit", "kitModel"), ("tool", "seatModel"))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def choice(key, title, **extra):
    return {"const": key, "title": title, **extra}


def size_label(variant):
    options = variant["options"]
    if list(options) in (["Thread", "Length"], ["Diameter", "Length"]):
        return " × ".join(options.values())
    return " · ".join(f"{k} {v}" for k, v in options.items()) or variant["id"]


def sizes(item):
    for variant in item["variants"]:
        yield choice(variant["id"], size_label(variant))


def summary(values):
    return " · ".join(f"{k} {v}" for k, v in values.items())


def editable(doc):
    if doc.get("links") or not doc.get("params") or doc.get("units") != "mm":
        return False
    for rule in doc.get("configs", {}).get("rules", []):
        if (rule["condition"]["type"] not in ("always", "parameter")
                or rule["effect"]["type"] not in ("allow_parameter_values", "drive_suppression")):
            return False
    parents = {p["id"]: p["parent"] for p in doc.get("components", [])}
    placements = doc.get("occurrences", [])
    return (set(parents) == {o["component"] for o in placements}
            and all(parents[o["component"]] == o["parent"] for o in placements))


def classify(variant, load):
    variant["editable_modes"] = []
    variant["assembly_modes"] = []
    for mode, key in MODES:
        if variant.get(key):
            doc = json.loads(load(variant[key]))
            if doc.get("assembly"):
                variant["assembly_modes"].append(mode)
            if editable(doc):
                variant["editable_modes"].append(mode)


def menu(items):
    # Only the differences from this menu need to fit SolidCraft's user settings.
    # Each mode is absent, fixed, editable, or an editable assembly.
    def state(v, mode, key):
        if not v.get(key):
            return "-"
        if mode not in v["editable_modes"]:
            return "f"
        return "a" if mode in v["assembly_modes"] else "e"

    return {i["id"]: [i["name"], i["group"], [
        [v["id"], size_label(v), "".join(state(v, m, k) for m, k in MODES)]
        for v in i["variants"]]] for i in items}


def details(item, variant):
    return {
        "category": item["group"],
        "name": f'{item["name"]} · {size_label(variant)}',
        "specs": summary(variant["specs"]),
        "fit": summary(variant["seat"]),
        "source_url": f'{SITE_URL}#part={item["id"]}&size={variant["id"]}',
        **{mode: variant.get(key) for mode, key in MODES},
        **{k: variant[k] for k in ("editable_modes", "assembly_modes")},
    }


def size_row(variant):
    row = {k: variant[k] for k in ("options", "specs", "seat", "editable_modes", "assembly_modes")}
    row["modes"] = [mode for mode, key in MODES if variant.get(key)]
    return row


def family_row(item):
    metadata = {k: item[k] for k in ("id", "name", "standard", "source", "description")}
    metadata.update(category=item["group"], size_count=len(item["variants"]))
    terms = [item["id"], item["name"], item["standard"], *item["keywords"]]
    aliases = [re.sub(r"\s+", "", term) for term in terms if " " in term]
    designations = {}
    for variant in item["variants"]:
        options = variant["options"]
        keys = {variant["id"]}
        if "Bearing number" in options:
            keys.add(options["Bearing number"].lower())
        if list(options) in (["Thread", "Length"], ["Diameter", "Length"]):
            keys.add("x".join(v.lower().removesuffix(" mm") for v in options.values()))
        for key in sorted(keys):
            if any(c.isdigit() for c in key):
                designations[key] = variant["id"] if key not in designations else None
    return [" ".join(terms + aliases).lower(), metadata, designations]


def write_snapshot(staging, catalog, fetch):
    """Build an immutable revision. No downloaded code or plugin files go into it."""
    def write(name, data):
        raw = compact(data)
        check(len(raw) <= MIB, f"SolidCraft's catalog file limit exceeded: {name}")
        (staging / name).write_bytes(raw)

    objects = staging / "objects"
    objects.mkdir()
    seen = {}
    items = catalog["items"]
    for item in items:
        rows = []
        check(len(item["variants"]) <= 256, f'Too many sizes for {item["id"]}')
        for v in item["variants"]:
            docs = {}
            for mode, key in MODES:
                if v.get(key):
                    path = v[key]
                    if path not in seen:
                        raw = document(fetch(path))
                        digest = hashlib.sha256(raw).hexdigest()
                        count = (len(raw) + MIB - 1) // MIB
                        for n in range(count):
                            (objects / f"{digest}-{n}").write_bytes(raw[n*MIB:(n+1)*MIB])
                        seen[path] = [digest, count]
                    docs[path] = seen[path]
            def load(path):
                digest, count = docs[path]
                return b"".join((objects / f"{digest}-{n}").read_bytes() for n in range(count))
            classify(v, load)
            label = size_label(v)
            check(label.isprintable() and len(label) <= 256, "Unsupported size label")
            selected = details(item, v)
            for mode, key in MODES:
                if v.get(key):
                    selected[mode] = docs[v[key]]
            rows.append([{"id": v["id"], "title": label, "source_url": selected["source_url"],
                          **size_row(v)}, selected])
        write(f'parts-{item["id"]}.json', rows)
    write("search.json", [family_row(i) for i in items])
    write("menu.json", menu(items))
