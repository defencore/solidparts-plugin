"""Build the offline catalog lookup tables and their read-only command schemas."""

import json

import zstandard

import feed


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

    category = {"type": "string", "description": "Path from solidparts.categories, e.g. mechanisms or motion/bearings. Omit for all parts."}
    return [
        entry("categories", "Browse immediate subcategories and counts for the whole branch. Pass an item id as category to drill down or search.", {
            "category": category,
        }, []),
        entry("search", "Find part and mechanism families. Pass an item id to solidparts.sizes.", {
            "query": {"type": "string", "description": "Name, keyword, standard or size, e.g. Geneva drive, ISO 4762 M6x20 or 608-2RS."},
            "category": category,
            "assembly": {"type": "boolean", "description": "True for families classified as Assembly in the catalog, false to exclude them. For native assembly support check sizes.assembly_modes."},
        }, []),
        entry("match", "Find nominal sizes across families using ALL filters on the same size. Check tolerances separately. Returns part and size IDs for describe or insert.", {
            "category": category,
            "part": {"type": "string", "description": "Optional family ID."},
            "editable": {"type": "boolean", "description": "Filter by editable model geometry."},
            "filters": {"type": "object", "minProperties": 1, "maxProperties": 12,
                        "description": 'Labels from sizes.options, specs or seat. Exact catalog text or inclusive range with unit. Example {"Bore":"8 mm","Outside diameter":{"max":22,"unit":"mm"},"Width":"7 mm"}.',
                        "additionalProperties": {"oneOf": [
                            {"type": "string"}, {"type": "object", "properties": {
                                "min": {"type": "number"}, "max": {"type": "number"},
                                "unit": {"type": "string", "enum": ["mm", "deg", "count", "ratio"]}},
                                "required": ["unit"], "additionalProperties": False}]}},
        }, ["filters"]),
        entry("engineering", "Read family application, operating phases and axis positions plus paged direct bill of materials in items. Follow build rows with another engineering call. Catalog data only, not live dimensions.", {
            "part": {"type": "string", "description": "Family ID from search."},
            "cycle": {"type": "number", "minimum": 0, "maximum": 100,
                      "description": "For families with axis_count, return nominal_pose at this cycle percent instead of all keyframes. Compare with joint.list after configure."},
            "supply": {"type": "string", "enum": ["buy", "make", "quote", "build"],
                       "description": "Optional BOM line filter."},
        }, ["part"]),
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
            families.append(feed.family_row(item))
            variants = {v["id"]: feed.size_row(v) for v in item["variants"]}
            start = output.tell()
            raw = encode(variants)
            output.write(compressor.compress(raw))
            offsets[item["id"]] = [start, output.tell(), len(raw)]
    (build / "categories.json").write_bytes(encode({g["id"]: g["name"] for g in catalog["groups"]}))
    (build / "search.zst").write_bytes(compressor.compress(encode(families)))
    (build / "selection.zst").write_bytes(compressor.compress(encode(feed.selection(catalog["items"]))))

    # Read the size frame or a small group of engineering notes directly by
    # family ID. No CAD documents or full-catalog JSON on either path.
    items = sorted(catalog["items"], key=lambda i: i["id"])
    rows = []
    with (build / "engineering.bin").open("wb") as output:
        for pos in range(0, len(items), 24):
            group = items[pos:pos + 24]
            raw = encode({i["id"]: i.get("engineering", {}) for i in group})
            start = output.tell()
            output.write(compressor.compress(raw))
            frame = [start, output.tell(), len(raw)]
            for i in group:
                key = i["id"]
                rows.append(f"({json.dumps(key)}, {offsets[key]}, {frame})")
    (build / "frames.rs").write_text("&[\n" + ",\n".join(rows) + "\n]\n")
