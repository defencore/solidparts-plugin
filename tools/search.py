"""Build the offline catalog lookup tables and their read-only command schemas."""

import json
import re

import zstandard


def entries():
    paging = {
        "limit": {"type": "integer", "minimum": 1, "maximum": 256, "default": 20},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
    }

    def entry(name, description, fields, required):
        return {
            "name": name, "effect": "read", "host_ui": False,
            "input_schema": {
                "type": "object", "description": description, "additionalProperties": False,
                "properties": {**fields, **paging}, "required": required,
            },
        }

    return [
        entry("search", "Find SolidParts families. Pass an item id to solidparts.sizes.", {
            "query": {"type": "string", "description": "Name, keyword, standard or size, e.g. ISO 4762 M6x20 or 608-2RS."},
            "category": {"type": "string", "description": "Category path, e.g. motion or motion/bearings."},
        }, []),
        entry("sizes", "List size ids, dimensions and insertion modes for solidparts.insert.", {
            "part": {"type": "string", "description": "Family id from solidparts.search."},
            "query": {"type": "string", "description": "Size or designation, e.g. M6x20 or 608."},
        }, ["part"]),
    ]


def build_index(catalog, build):
    def encode(data):
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

    # Preserve catalog order. Keep the text for filtering out of the public replies.
    families = []
    offsets = {}
    compressor = zstandard.ZstdCompressor(level=8)
    with (build / "sizes.bin").open("wb") as output:
        for item in catalog["items"]:
            metadata = {k: item[k] for k in ("id", "name", "standard", "source", "description")}
            metadata.update(category=item["group"], size_count=len(item["variants"]))
            terms = [item["id"], item["name"], item["standard"], *item["keywords"]]
            # Search both ISO 4762 and ISO4762, including alternative DIN references.
            aliases = [re.sub(r"\s+", "", term) for term in terms if " " in term]
            # Only preselect an exact designation. A partial match such as "M6"
            # must never choose a screw length on behalf of the user.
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
            families.append([" ".join(terms + aliases).lower(), metadata, designations])

            # One frame per family, independent of its CAD geometry and dialog records.
            variants = {}
            for variant in item["variants"]:
                row = {key: variant[key] for key in ("options", "specs", "seat", "editable_modes", "assembly_modes")}
                row["modes"] = [mode for mode, key in (
                    ("model", "model"), ("kit", "kitModel"), ("tool", "seatModel")
                ) if variant.get(key)]
                variants[variant["id"]] = row
            start = output.tell()
            raw = encode(variants)
            output.write(compressor.compress(raw))
            offsets[item["id"]] = [start, output.tell(), len(raw)]
    (build / "search.json").write_bytes(encode(families))
    (build / "sizes.json").write_bytes(encode(offsets))
